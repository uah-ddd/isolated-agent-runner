"""runner.json and public interface contracts: parsing and the rules that govern them."""
from __future__ import annotations

import json
import re

from .errors import RunnerError
from .files import File, check_paths, digest, safe_path

NAME = re.compile(r"[a-z][a-zA-Z0-9]*")
NEW_MODULE_NAME = re.compile(r"[a-z][a-zA-Z0-9]{0,63}")
IMAGE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:@-]*")
VERSION = re.compile(r"\d+\.\d+\.\d+")
CONTRACT_BLOCK = re.compile(r"```runner-interface\s*\n(.*?)\n```", re.DOTALL)
GUIDE = "interface.inquiry.md"
RECEIPTS = "dependencyReceipts.json"
RECEIPT_FIELDS = {"module", "artifact", "version", "sourcePath", "sha256", "providerCommit", "destination"}
CONFIG = "runner.json"


def public_guide(module: str) -> str:
    return f"{module}.inquiry.md"


def input_path(module: str, artifact: str) -> str:
    return f"inputs/{module}/{artifact}"


def module_files(files: dict[str, File], module: str) -> dict[str, File]:
    """The module's own tree, with paths relative to its directory."""
    prefix = module + "/"
    return {name[len(prefix):]: file for name, file in files.items() if name.startswith(prefix)}


def project_entries(module: str, internal: dict[str, File]) -> dict[str, File]:
    """Map a module tree to project paths, adding the root copy of its public guide."""
    entries = {f"{module}/{name}": file for name, file in internal.items()}
    entries[public_guide(module)] = internal[GUIDE]
    return entries


def _check_module_spec(name, spec):
    if not NAME.fullmatch(name):
        raise ValueError(f"Invalid module name: {name}")
    if not isinstance(spec, dict) or set(spec) - {"image", "checks", "readableModules"}:
        raise ValueError(f"Unknown module settings: {name}")
    if not isinstance(spec.get("image"), str) or not IMAGE.fullmatch(spec["image"]):
        raise ValueError(f"Invalid container image: {name}")
    checks = spec.get("checks", [])
    if not checks or not all(isinstance(c, list) and c and all(isinstance(s, str) and s for s in c) for c in checks):
        raise ValueError(f"At least one check command is required for {name}")
    if not isinstance(spec.get("readableModules", []), list):
        raise ValueError("readableModules must be a list")


def parse_config(raw: bytes) -> dict:
    try:
        config = json.loads(raw)
        if config["formatVersion"] != 1 or not isinstance(config["modules"], dict) or not config["modules"]:
            raise ValueError("Invalid version/modules")
        paths = []
        for name, spec in config["modules"].items():
            _check_module_spec(name, spec)
            paths += [f"{name}/{GUIDE}", public_guide(name)]
        check_paths(paths)
        for name, spec in config["modules"].items():
            if any(other not in config["modules"] or other == name for other in spec.get("readableModules", [])):
                raise ValueError(f"Invalid readableModules for {name}")
        return config
    except (ValueError, KeyError, TypeError) as exc:
        raise RunnerError(f"Invalid runner.json: {exc}") from exc


def config_of(files: dict[str, File]) -> dict:
    """The parsed runner.json of a commit."""
    raw = files.get(CONFIG)
    if raw is None:
        raise RunnerError("Missing runner.json")
    return parse_config(raw.content)


def interface_contract(file: File, module: str) -> dict:
    """The single runner-interface JSON block of a guide, validated."""
    try:
        text = file.content.decode("utf-8")
        blocks = CONTRACT_BLOCK.findall(text)
        if len(blocks) != 1:
            raise ValueError("Expected exactly one runner-interface JSON block")
        value = json.loads(blocks[0])
        if not isinstance(value, dict) or set(value) != {"module", "version", "artifacts"} or value["module"] != module:
            raise ValueError("Invalid interface fields or module")
        if not isinstance(value["version"], str) or not VERSION.fullmatch(value["version"]):
            raise ValueError("Expected x.y.z version")
        if not isinstance(value["artifacts"], dict):
            raise ValueError("artifacts must be an object")
        for key, path in value["artifacts"].items():
            if not NAME.fullmatch(key):
                raise ValueError("Invalid artifact id")
            safe_path(path)
        # Guides are read from outside the module, so relative links would not resolve.
        for target in re.findall(r"\]\(([^)]+)\)", text):
            if not target.startswith(("https://", "http://", "module:", "#")):
                raise ValueError("Public guides must use module: references, anchors or web URLs")
        if re.search(r"^\s*\[[^]]+\]:", text, re.MULTILINE):
            raise ValueError("Reference-style links are not supported in public guides")
        return value
    except (ValueError, KeyError, TypeError, UnicodeError) as exc:
        raise RunnerError(f"Invalid public interface for {module}: {exc}") from exc


def _version(contract):
    return tuple(map(int, contract["version"].split(".")))


def check_compatible(module: str, old: dict[str, File], new: dict[str, File]) -> dict:
    """MVP rule: same major, nondecreasing version, declared artifact paths never move or vanish."""
    if GUIDE not in new:
        raise RunnerError("Module cannot remove interface.inquiry.md")
    previous, current = interface_contract(old[GUIDE], module), interface_contract(new[GUIDE], module)
    if _version(current) < _version(previous) or _version(current)[0] != _version(previous)[0]:
        raise RunnerError("MVP publication permits only nondecreasing versions within the current major")
    if previous != current and _version(current) <= _version(previous):
        raise RunnerError("Interface changes require a version increment")
    for key, path in previous["artifacts"].items():
        if current["artifacts"].get(key) != path:
            raise RunnerError(f"Breaking artifact contract: {key}")
    for path in current["artifacts"].values():
        if path not in new:
            raise RunnerError(f"Published artifact is missing: {path}")
    return current


def visible_guides(files: dict[str, File], config: dict, module: str) -> dict[str, File]:
    """Public guides a module may read: its own and those of its readableModules."""
    guides = {}
    for provider in [module, *config["modules"][module].get("readableModules", [])]:
        path, internal = public_guide(provider), f"{provider}/{GUIDE}"
        if path not in files or internal not in files or files[path] != files[internal]:
            raise RunnerError(f"Published and internal interfaces are inconsistent: {provider}")
        interface_contract(files[path], provider)
        guides[path] = files[path]
    return guides


def resolve_artifact(files: dict[str, File], config: dict, caller: str, request: str):
    """Resolve 'provider:artifactId' for caller; return the file and its provenance receipt."""
    parts = request.split(":") if isinstance(request, str) else []
    if len(parts) != 2:
        raise RunnerError("Artifact request must be module:artifactId")
    provider, artifact = parts
    if provider not in config["modules"][caller].get("readableModules", []):
        raise RunnerError(f"{caller} cannot call {provider}")
    guide = files.get(public_guide(provider))
    if guide is None:
        raise RunnerError(f"Missing public guide: {provider}")
    contract = interface_contract(guide, provider)
    if artifact not in contract["artifacts"]:
        raise RunnerError(f"Unknown public artifact: {request}")
    path = f"{provider}/{contract['artifacts'][artifact]}"
    if path not in files:
        raise RunnerError(f"Missing artifact: {request}")
    return files[path], {"module": provider, "artifact": artifact, "version": contract["version"],
                         "sourcePath": path, "sha256": digest(files[path].content)}


def load_receipts(workspace: dict[str, File]) -> list[dict]:
    """Receipts persisted by an earlier run; each must still match its stored input copy."""
    raw = workspace.get(RECEIPTS)
    if raw is None:
        return []
    try:
        receipts = json.loads(raw.content)
        if not isinstance(receipts, list):
            raise ValueError("Expected an array")
        for receipt in receipts:
            if not isinstance(receipt, dict) or set(receipt) != RECEIPT_FIELDS or not all(isinstance(v, str) for v in receipt.values()):
                raise ValueError("Invalid receipt fields")
            if receipt["destination"] != input_path(receipt["module"], receipt["artifact"]):
                raise ValueError("Invalid receipt destination")
            stored = workspace.get(receipt["destination"])
            if stored is None or digest(stored.content) != receipt["sha256"]:
                raise ValueError("Stored input does not match its receipt")
        return receipts
    except (ValueError, KeyError, TypeError) as exc:
        raise RunnerError(f"Invalid persisted dependency receipts: {exc}") from exc
