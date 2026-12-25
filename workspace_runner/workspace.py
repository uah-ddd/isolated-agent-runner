"""A task's view of the project: module copy plus inputs going in, sealed module tree coming out."""
from __future__ import annotations

import json
from pathlib import Path

from .contracts import RECEIPTS, check_compatible, input_path, load_receipts, module_files, resolve_artifact
from .errors import RunnerError
from .files import File, digest, dump_json


def assemble(files: dict[str, File], config: dict, module: str, requests: list[str], base: str):
    """The module tree plus requested public artifacts, and the receipts the host vouches for."""
    workspace = module_files(files, module)
    receipts = load_receipts(workspace)
    for request in requests:
        file, receipt = resolve_artifact(files, config, module, request)
        target = input_path(receipt["module"], receipt["artifact"])
        known = any(r["destination"] == target for r in receipts)
        if target in workspace and workspace[target] != file and not known:
            raise RunnerError(f"Input would overwrite an existing different file: {target}")
        workspace[target] = file
        receipt["providerCommit"] = base
        receipt["destination"] = target
        receipts = [r for r in receipts if r["destination"] != target] + [receipt]
    return workspace, receipts


def write_manifest(path: Path, *, base: str, module: str, environment: str,
                   workspace: dict[str, File], guides: dict[str, File], receipts: list[dict]) -> None:
    """Evidence of exactly what the task was given, and with which access."""
    entries = {f"{module}/{name}": {"sha256": digest(f.content), "access": "rw"} for name, f in workspace.items()}
    entries.update({name: {"sha256": digest(f.content), "access": "ro"} for name, f in guides.items()})
    dump_json(path, {"baseCommit": base, "module": module, "environment": environment, "files": entries,
                     "inputReceipts": receipts})


def seal(module: str, original: dict[str, File], outputs: dict[str, File], receipts: list[dict]) -> dict[str, File]:
    """Apply the host's rules to collected outputs. Receipts come from the host, never from the task."""
    if receipts:
        for receipt in receipts:
            value = outputs.get(receipt["destination"])
            if value is None or digest(value.content) != receipt["sha256"]:
                raise RunnerError("A supplied dependency input was changed or removed")
        outputs[RECEIPTS] = File((json.dumps(receipts, indent=2) + "\n").encode())
    elif RECEIPTS in outputs and outputs[RECEIPTS] != original.get(RECEIPTS):
        raise RunnerError("Only the runner can change dependencyReceipts.json")
    check_compatible(module, original, outputs)
    return outputs
