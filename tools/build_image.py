"""Build the default task image (templates.DEFAULT_IMAGE) from docker/Dockerfile."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workspace_runner.templates import DEFAULT_IMAGE  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(subprocess.call(["docker", "build", "--tag", DEFAULT_IMAGE, str(ROOT / "docker")]))
