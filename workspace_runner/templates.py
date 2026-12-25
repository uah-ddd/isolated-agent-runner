"""Starter files for new modules, shared by `init` and `create-module`."""
from __future__ import annotations

import datetime
import json

from .contracts import GUIDE
from .files import File

DEFAULT_IMAGE = "module-runner-python:3.14"  # built from docker/Dockerfile


def _front_matter(description: str) -> str:
    return (f"---\ndescription: {description}\nversion: 1.0.0\nupdated: {datetime.date.today().isoformat()}\n"
            "inquiry_version: 1.0.0\nformat_version: 1\n---\n")


def interface_guide(module: str, description: str = "") -> str:
    contract = json.dumps({"module": module, "version": "1.0.0", "artifacts": {"catalog": "catalog.json"}}, indent=2)
    summary = json.dumps(description or f"Public artifact contract for {module}", ensure_ascii=False)
    return f'''{_front_matter(summary)}
# {module}

## Public artifacts · 问者: consumer modules

- **read-catalog** Does a read of module:{module}:catalog return a JSON object with a module string and an items array？
  - 答: Report — request the artifact by module and artifact ID; the runner supplies content and a versioned receipt.
  - 验: Parse the returned JSON and check that module equals "{module}" and items is an array.
  - 状态: 待验

```runner-interface
{contract}
```
'''


def dependencies_guide(module: str) -> str:
    return f'''{_front_matter(f"Dependency intent for {module}")}
# {module} dependencies

## Dependencies · 问者: module maintainer

- **dependency-intent** Are external artifact dependencies and their purpose recorded before they are relied on？
  - 答: Report — no external artifacts are required by the initial module. The runner records supplied inputs in dependencyReceipts.json; update this guide when adding a dependency.
  - 状态: 待验
'''


def default_checks(module: str) -> list[list[str]]:
    script = ("import json; from pathlib import Path; x=json.loads(Path('catalog.json').read_text()); "
              f"assert x['module']=={module!r}; assert isinstance(x['items'], list)")
    return [["python", "-c", script]]


def module_spec(module: str, image: str, readable_modules: list[str]) -> dict:
    return {"image": image, "readableModules": list(readable_modules), "checks": default_checks(module)}


def starter_files(module: str, description: str = "") -> dict[str, File]:
    """A minimal module that passes its own default check immediately."""
    catalog = json.dumps({"module": module, "items": []}, indent=2) + "\n"
    return {
        GUIDE: File(interface_guide(module, description).encode("utf-8")),
        "dependencies.inquiry.md": File(dependencies_guide(module).encode("utf-8")),
        "catalog.json": File(catalog.encode("utf-8")),
    }
