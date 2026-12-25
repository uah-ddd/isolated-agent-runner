"""Publishing a ready candidate: integrate it, check it in isolation, then move the branch.

Only integration and the final compare-and-swap hold the project lock. The checks, which can
take minutes, run without it, so other modules can start tasks or publish meanwhile. If the
branch moved during the checks, the candidate is integrated onto the new head and rechecked.
"""
from __future__ import annotations

from dataclasses import dataclass

from .contracts import check_compatible, config_of, module_files, public_guide, resolve_artifact, visible_guides
from .errors import ConflictError, PreconditionError, RunnerError
from .executors import Context
from .files import File, digest
from .jobs import advance

ATTEMPTS = 3


@dataclass
class Integration:
    current: str  # the branch head the candidate was integrated onto
    merged: str
    workspace: dict[str, File]
    guides: dict[str, File]
    checks: list[list[str]]


class Publisher:
    def __init__(self, repo, store, checker, project_lock):
        self.repo, self.store, self.checker, self.project_lock = repo, store, checker, project_lock

    def ensure_no_pending(self) -> None:
        pending = [job["id"] for job in self.store.all() if job["state"] in {"publishing", "needs_recovery"}]
        if pending:
            raise PreconditionError("Recover pending publication first: " + ", ".join(pending))

    def publish(self, job: dict) -> None:
        """Publish a ready job. The caller holds the module lock and records failures."""
        job.pop("error", None)
        for _ in range(ATTEMPTS):
            with self.project_lock():
                plan = self._integrate(job)
                advance(self.store, job, "validating", integratedCommit=plan.merged, checks=[])
            self._run_checks(job, plan)
            with self.project_lock():
                self.ensure_no_pending()
                self.repo.clean()
                if self.repo.head() == plan.current:
                    self.land(job, plan.current, plan.merged)
                    return
        raise ConflictError(f"Branch kept moving during validation ({ATTEMPTS} attempts); candidate retained")

    def land(self, job: dict, old: str, new: str) -> None:
        """Record the intent, move the branch, update the checkout. The caller holds the project lock."""
        advance(self.store, job, "publishing", publishOld=old, publishNew=new)
        self.repo.publish_ref(job["branch"], old, new)
        self.repo.materialize(old, new)
        advance(self.store, job, "completed", publishedCommit=new)

    def finish(self, job: dict) -> None:
        """Complete an interrupted publication from its recorded intent. The caller holds the project lock."""
        old, new = job["publishOld"], job["publishNew"]
        if self.repo.branch() != job["branch"]:
            raise ConflictError("Cannot recover after switching the managed branch")
        if self.repo.head() == old:
            self.repo.clean()
            self.repo.publish_ref(job["branch"], old, new)
        elif self.repo.head() != new:
            raise ConflictError("Cannot recover: managed branch diverged from the publication intent")
        self.repo.recover_materialization(old, new)
        advance(self.store, job, "completed", publishedCommit=new)

    def _integrate(self, job: dict) -> Integration:
        self.ensure_no_pending()
        self.repo.clean()
        module, current = job["module"], self.repo.head()
        before, latest = self.repo.files(job["baseCommit"]), self.repo.files(current)
        config = config_of(latest)
        self._check_inputs_unchanged(job, before, latest, config)
        merged = self.repo.integrate(current, job["candidateCommit"], job["baseCommit"],
                                     f"Integrate {module} (job {job['id']})")
        for name in self.repo.changed_paths(current, merged):
            if not name.startswith(module + "/") and name != public_guide(module):
                raise RunnerError(f"Out-of-scope candidate change: {name}")
        files = self.repo.files(merged)
        workspace = module_files(files, module)
        check_compatible(module, module_files(latest, module), workspace)
        return Integration(current, merged, workspace, visible_guides(files, config, module),
                           config["modules"][module]["checks"])

    def _check_inputs_unchanged(self, job, before, latest, config) -> None:
        """The candidate was built against baseCommit; refuse if anything it relied on moved."""
        module = job["module"]
        base_config = config_of(before)
        old, new = base_config["modules"][module], config["modules"].get(module)

        def execution(spec):
            return {key: value for key, value in spec.items() if key != "readableModules"}

        # Added read permissions are fine (e.g. a module created meanwhile); any other change is not.
        if new is None or execution(old) != execution(new) or \
                not set(old.get("readableModules", [])).issubset(new.get("readableModules", [])):
            raise ConflictError("Module permissions or execution configuration changed; rerun task")
        for name in visible_guides(before, base_config, module):
            if name != public_guide(module) and latest.get(name) != before[name]:
                raise ConflictError(f"Dependency guide changed since the snapshot: {name}; rerun task")
        for receipt in job["inputReceipts"]:
            resolve_artifact(latest, config, module, f"{receipt['module']}:{receipt['artifact']}")
            source = latest.get(receipt["sourcePath"])
            if source is None or digest(source.content) != receipt["sha256"]:
                raise ConflictError("Dependency artifact changed; rerun task")

    def _run_checks(self, job: dict, plan: Integration) -> None:
        """Each check runs in a fresh sandbox on exactly the tree that would be published."""
        folder = self.repo.state / "jobs" / job["id"]
        for index, argv in enumerate(plan.checks):
            resource = f"{job['id']}-check-{index}"
            if resource not in job["resources"]:
                job["resources"].append(resource)
                self.store.put(job)
            log = folder / f"check-{index}.log"
            checker = self.checker(Context(resource, job["module"], job["imageId"], folder, log))
            try:
                checker.preflight()
                checker.prepare(plan.workspace, plan.guides)
                checker.execute(argv, job["timeout"])
            finally:
                try:
                    errors = checker.cleanup()
                except RunnerError as exc:
                    errors = [str(exc)]
                if errors:
                    job.setdefault("cleanupErrors", []).extend(errors)
            job["checks"].append({"command": argv, "exitCode": 0, "log": str(log)})
            self.store.put(job)
