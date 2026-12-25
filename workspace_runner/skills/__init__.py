"""The Inquiry skill bundled with the runner: the rules every module document follows."""
from __future__ import annotations

import re
from pathlib import Path

from ..files import File

ROOT = Path(__file__).resolve().parent / "inquiry"
FILES = ("SKILL.md", "references/examples.md")


def inquiry_files() -> dict[str, File]:
    return {name: File((ROOT / name).read_bytes()) for name in FILES}


def inquiry_version() -> str:
    """The version declared in the skill's own front matter, so documents cannot drift from it."""
    text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    match = re.search(r'^  version: "(\d+\.\d+\.\d+)"$', text, re.MULTILINE)
    if match is None:
        raise ValueError("The bundled Inquiry skill declares no version")
    return match[1]
