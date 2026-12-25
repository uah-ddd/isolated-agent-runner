"""The single entry point used by the CLI and the web UI: validated requests in, jobs out."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from . import proc
from . import workspace as task_view
from .contracts import (CONFIG, NEW_MODULE_NAME, check_compatible, config_of, module_files, parse_config,
                        project_entries, public_guide, resolve_artifact, visible_guides)
from .errors import ConflictError, RunnerError
from .executors import CHECKS, DEFAULT, Context
from .files import File, check_files, dump_json, write_directory
from .gitrepo import Repository
from .jobs import TERMINAL, advance, fail, new_job
from .locks import lock
from .publication import Publisher
from .store import Store
from .templates import DEFAULT_IMAGE, module_spec, starter_files

MAX_PROMPT = 32_000
MAX_TIMEOUT = 3600


@dataclass(frozen=True)
class RunRequest:
    """A validated task request. The CLI and the web UI only construct one of these."""
    module: str
    backend: str
    command: tuple
    timeout: float
    inputs: tuple = ()
    publish: bool = False
    prompt: str = ""
    model: str = ""

    @classmethod
    def parse(cls, payload: dict, executors: dict) -> "RunRequest":
        backend = payload.get("backend", "docker")
        executor = executors.get(backend) if isinstance(backend, str) else None
        if executor is None:
            raise RunnerError("Unknown executor")
        module = payload.get("module")
        if not isinstance(module, str) or not module:
            raise RunnerError("Unknown module")
        if executor.takes_prompt:
            prompt, model = payload.get("prompt", ""), payload.get("model", "")
            if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT:
                raise RunnerError(f"请填写任务描述，最多 {MAX_PROMPT} 字符")
            if not isinstance(model, str) or len(model) > 100 or "\0" in model:
                raise RunnerError("Invalid model")
            command = list(executor.default_command)
        else:
            prompt = model = ""
            command = payload.get("command")
            if not isinstance(command, list) or not command or \
                    not all(isinstance(v, str) and v and "\0" not in v for v in command):
                raise RunnerError("命令必须是非空 JSON 字符串数组")
        timeout = payload.get("timeout", 120)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= MAX_TIMEOUT:
            raise RunnerError(f"超时时间应大于 0 且不超过 {MAX_TIMEOUT} 秒")
        inputs = payload.get("inputs", [])
        if not isinstance(inputs, list) or not all(isinstance(v, str) for v in inputs):
            raise RunnerError("输入必须是 module:artifact 格式的数组")
        publish = payload.get("publish", False)
        if not isinstance(publish, bool):
            raise RunnerError("Invalid publish flag")
        return cls(module, backend, tuple(command), timeout, tuple(inputs), publish, prompt, model)


class Service:
    def __init__(self, project: Path, executors: dict | None = None):
        self.repo = Repository(project)
        self.store = Store(self.repo.state)
        self.executors = {**DEFAULT, **(executors or {})}
        self.publisher = Publisher(self.repo, self.store, self.executors[CHECKS], self.project_lock)

    def project_lock(self):
        return lock(self.repo.state / "locks" / "publication.lock", wait_seconds=60)

    def module_lock(self, module: str):
        # Module names come from validated configuration or persisted jobs only.
        return lock(self.repo.state / "locks" / f"{module}.lock")

    def request(self, payload: dict) -> RunRequest:
        return RunRequest.parse(payload, self.executors)

    def snapshot(self, module: str):
        """A consistent committed view of the project for one module."""
        with self.project_lock():
            self.publisher.ensure_no_pending()
            self.repo.clean()
            base, branch = self.repo.head(), self.repo.branch()
            files = self.repo.files(base)
            config = config_of(files)
            if module not in config["modules"]:
                raise RunnerError(f"Unknown module: {module}")
            visible_guides(files, config, module)
            return base, branch, files, config
    def run(self, request: RunRequest) -> dict:
        """Execute one task on a copy of its module and keep the result as a candidate commit."""
        executor_class = self.executors[request.backend]
        base, branch, files, config = self.snapshot(request.module)
        with self.module_lock(request.module):
            busy = [job for job in self.store.all() if job["module"] == request.module and job["state"] not in TERMINAL]
            if busy:
                raise RunnerError(f"Module has an unfinished job: {busy[0]['id']}; publish or recover it first")
            spec = config["modules"][request.module]
            extra = {"prompt": request.prompt, "model": request.model} if executor_class.takes_prompt else {}
            job = new_job(module=request.module, base=base, branch=branch, backend=request.backend,
                          isolation=executor_class.isolation, command=list(request.command), image=spec["image"],
                          timeout=request.timeout, **extra)
            if executor_class.tracks_resources:
                job["resources"].append(job["id"])
            folder = self.repo.state / "jobs" / job["id"]
            folder.mkdir(parents=True)
            self.store.put(job)
            executor = executor_class(Context(job["id"], request.module, spec["image"], folder, folder / "agent.log"),
                                      prompt=request.prompt, model=request.model)
            try:
                job["imageId"] = executor.preflight()
                task_files, job["inputReceipts"] = task_view.assemble(files, config, request.module,
                                                                      list(request.inputs), base)
                guides = visible_guides(files, config, request.module)
                task_view.write_manifest(folder / "manifest.json", base=base, module=request.module,
                                         image_id=job["imageId"], workspace=task_files, guides=guides,
                                         receipts=job["inputReceipts"])
                self.store.put(job)
                executor.prepare(task_files, guides)
                advance(self.store, job, "running")
                executor.execute(list(request.command), request.timeout)
                advance(self.store, job, "collecting")
                outputs = task_view.seal(request.module, module_files(files, request.module),
                                         executor.collect(), job["inputReceipts"])
                dump_json(folder / "outputs.json", {name: file.encoded() for name, file in outputs.items()})
                candidate = self.repo.build_commit(folder / "candidate.index", base,
                                                   project_entries(request.module, outputs),
                                                   f"Update {request.module} (job {job['id']})",
                                                   remove_prefix=request.module + "/")
                self.repo.keep(job["id"], candidate)
                advance(self.store, job, "ready", candidateCommit=candidate)
                if request.publish:
                    self.publisher.publish(job)
                return job
            except (Exception, KeyboardInterrupt) as exc:
                fail(self.store, job, exc)
                raise
            finally:
                self._cleanup(job, executor)
    def _cleanup(self, job: dict, executor) -> None:
        try:
            errors = executor.cleanup()
        except RunnerError as exc:
            errors = [str(exc)]
        if errors:
            job["cleanupErrors"] = errors
            self.store.put(job)

    def publish(self, job_id: str) -> dict:
        job = self.store.get(job_id)
        with self.module_lock(job["module"]):
            job = self.store.get(job_id)  # re-read: it may have changed before the lock was ours
            if job["state"] != "ready":
                raise RunnerError(f"Job is not ready: {job['state']}")
            try:
                self.publisher.publish(job)
            except (Exception, KeyboardInterrupt) as exc:
                fail(self.store, job, exc)
                raise
        return job

    def status(self, job_id: str | None = None):
        return self.store.get(job_id) if job_id else self.store.all()

    def cancel(self, job_id: str) -> dict:
        """Retire an idle candidate. The commit stays pinned for inspection but can never publish."""
        job = self.store.get(job_id)
        with self.module_lock(job["module"]):
            job = self.store.get(job_id)
            if job["state"] != "ready":
                raise RunnerError("cancel accepts idle ready jobs only; interrupt a running CLI, then recover it")
            return advance(self.store, job, "cancelled",
                           error="Candidate cancelled; retained for inspection, cannot publish")

    def recover(self, job_id: str) -> dict:
        """Finish an interrupted publication, retire an orphaned execution, release leftovers.

        A live task or publisher holds the module lock, so recovery can never preempt one.
        Running it again changes nothing.
        """
        job = self.store.get(job_id)
        with self.module_lock(job["module"]):
            job = self.store.get(job_id)
            with self.project_lock():
                if job["state"] in {"publishing", "needs_recovery"}:
                    self.publisher.finish(job)
                elif job["state"] not in TERMINAL and job["state"] != "ready":
                    advance(self.store, job, "cancelled",
                            error="Orphaned execution cancelled by recovery; candidate retained if available")
            errors = []
            for resource in job["resources"]:
                try:
                    errors.extend(self.executors[CHECKS].release(resource))
                except RunnerError as exc:
                    errors.append(str(exc))
            job["cleanupErrors"] = errors
            self.store.put(job)
        return job

    def read(self, caller: str, request: str) -> dict:
        """One declared public artifact as caller may see it, with its provenance receipt."""
        base, _, files, config = self.snapshot(caller)
        file, receipt = resolve_artifact(files, config, caller, request)
        receipt["providerCommit"] = base
        return {"receipt": receipt, "file": file.encoded()}

    def create_module(self, module: str, *, description: str = "", image: str = DEFAULT_IMAGE,
                      readable_modules: list | None = None, expose_to_all: bool = True) -> dict:
        """Trusted project administration: add a module, its guide and its runner.json entry in one commit."""
        if not isinstance(module, str) or not NEW_MODULE_NAME.fullmatch(module):
            raise RunnerError("模块名应以小写字母开头，包含英文大小写字母和数字，最多 64 个字符")
        if not isinstance(description, str) or len(description) > 500 or "\0" in description:
            raise RunnerError("模块描述最多 500 个字符")
        if not isinstance(expose_to_all, bool):
            raise RunnerError("Invalid exposeToAll setting")
        readable = [] if readable_modules is None else readable_modules
        if not isinstance(readable, list) or not all(isinstance(name, str) for name in readable) \
                or len(set(readable)) != len(readable):
            raise RunnerError("调用模块列表必须是无重复的模块名数组")
        with self.module_lock(module), self.project_lock():
            self.publisher.ensure_no_pending()
            self.repo.clean()
            base, branch = self.repo.head(), self.repo.branch()
            config = config_of(self.repo.files(base))
            if any(name.casefold() == module.casefold() for name in config["modules"]):
                raise RunnerError(f"模块名已存在：{module}")
            if any(name not in config["modules"] for name in readable):
                raise RunnerError("所选调用模块不存在")
            if any(os.path.lexists(self.repo.root / path) for path in (module, public_guide(module))):
                raise RunnerError("模块目录或公开指南已存在，已保留原文件")
            config["modules"][module] = module_spec(module, image, readable)
            if expose_to_all:
                for name, spec in config["modules"].items():
                    if name != module:
                        spec.setdefault("readableModules", []).append(module)
            raw = (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            parse_config(raw)
            template = starter_files(module, description)
            check_compatible(module, template, template)
            updates = {**project_entries(module, template), CONFIG: File(raw)}
            job = new_job(module=module, base=base, branch=branch, backend="project-admin", isolation="trusted",
                          command=["runner", "create-module"], image=image, action="create-module",
                          description=description)
            folder = self.repo.state / "jobs" / job["id"]
            folder.mkdir(parents=True)
            self.store.put(job)
            try:
                candidate = self.repo.build_commit(folder / "registry.index", base, updates,
                                                   f"Create module {module} (job {job['id']})")
                self.repo.keep(job["id"], candidate)
                job["candidateCommit"] = candidate
                for name in self.repo.changed_paths(base, candidate):
                    if name != CONFIG and name != public_guide(module) and not name.startswith(module + "/"):
                        raise RunnerError(f"Module registration attempted an unrelated change: {name}")
                visible_guides(self.repo.files(candidate), config, module)
                self.repo.clean()
                if self.repo.head() != base:
                    raise ConflictError("项目版本已改变，请重新创建模块")
                advance(self.store, job, "validating")
                self.publisher.land(job, base, candidate)
                return job
            except (Exception, KeyboardInterrupt) as exc:
                fail(self.store, job, exc)
                raise


def doctor(executors: dict | None = None, project: Path | None = None) -> dict:
    """Host prerequisites: Git, the engine that runs publication checks, and the images the project names
    (the default image when no project is given)."""
    checker = {**DEFAULT, **(executors or {})}[CHECKS]
    images = [DEFAULT_IMAGE]
    if project is not None:
        repo = Repository(project)
        images = sorted({spec["image"] for spec in config_of(repo.files(repo.head()))["modules"].values()})
    return {"git": proc.run(["git", "--version"]).stdout.decode().strip(), **checker.doctor(images)}


def init_project(root: Path, modules: list[str], image: str = DEFAULT_IMAGE) -> dict:
    """Create a managed project in an empty directory. Every module may read every other one."""
    root = Path(root).resolve()
    if root.exists() and any(root.iterdir()):
        raise RunnerError("init requires an empty directory; existing files were not changed")
    if not modules or len(set(modules)) != len(modules):
        raise RunnerError("Module names must be nonempty and unique")
    config = {"formatVersion": 1, "modules": {
        name: module_spec(name, image, [other for other in modules if other != name]) for name in modules}}
    raw = (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    parse_config(raw)
    tree = {CONFIG: File(raw)}
    for name in modules:
        tree.update(project_entries(name, starter_files(name)))
    check_files(tree)
    root.mkdir(parents=True, exist_ok=True)
    write_directory(root, tree)
    repo = Repository.create(root, "Initialize managed module project")
    return {"project": str(root), "modules": list(modules), "commit": repo.head()}
