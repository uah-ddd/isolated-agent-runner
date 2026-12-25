"""Helper scripts run inside short-lived trusted containers. Task code never controls them."""
from ..files import MAX_ENTRIES, MAX_FILE, MAX_FILES, MAX_TOTAL

# Writes the module copy (owned by the task user, writable) and the public guides
# (owned by root, read-only) into their volumes.
SEED = r'''
import base64, json, os, pathlib, sys
p = json.load(sys.stdin)
for root, values, owner in [("/workspace", p["workspace"], 1000), ("/guides", p["guides"], 0)]:
    root = pathlib.Path(root)
    for name, f in values.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(f["data"]))
        os.chown(target, owner, owner)
        target.chmod((0o755 if f["mode"] == "100755" else 0o644) if owner else 0o444)
    if owner == 0:
        (root / p["module"]).mkdir(exist_ok=True)
    for folder, dirs, files in os.walk(root):
        os.chown(folder, owner, owner)
        os.chmod(folder, 0o755 if owner else 0o555)
'''

# Reads the module volume back. Links, hard links and special files are refused here,
# inside the container, before anything reaches the host.
EXPORT = r'''
import base64, json, os, pathlib, stat, sys
limits = json.load(sys.stdin)
root = pathlib.Path("/workspace")
result, total, visited = {}, 0, 0
def walk(folder):
    global total, visited
    for entry in os.scandir(folder):
        visited += 1
        if visited > limits["entries"]: raise RuntimeError("Too many filesystem entries")
        s = entry.stat(follow_symlinks=False)
        if stat.S_ISLNK(s.st_mode): raise RuntimeError("Symbolic links cannot be exported")
        if stat.S_ISDIR(s.st_mode):
            walk(entry.path)
        elif stat.S_ISREG(s.st_mode):
            if s.st_nlink != 1: raise RuntimeError("Hard links cannot be exported")
            if s.st_size > limits["file"]: raise RuntimeError("File exceeds output limit")
            total += s.st_size
            if total > limits["total"] or len(result) >= limits["files"]: raise RuntimeError("Output budget exceeded")
            name = pathlib.Path(entry.path).relative_to(root).as_posix()
            result[name] = {"data": base64.b64encode(pathlib.Path(entry.path).read_bytes()).decode(),
                            "mode": "100755" if s.st_mode & 0o111 else "100644"}
        else: raise RuntimeError("Special files cannot be exported")
walk(root)
print(json.dumps(result))
'''

# The exporter gets the host's budgets on stdin, so they are defined once, in files.py.
LIMITS = {"entries": MAX_ENTRIES, "file": MAX_FILE, "total": MAX_TOTAL, "files": MAX_FILES}
