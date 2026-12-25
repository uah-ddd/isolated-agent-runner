"""Local dashboard: a small HTTP API over Service, plus the static single-page UI.

Only 127.0.0.1 is served. Every request must name this server in Host; actions also need
the per-process token and, when the browser sends one, a same-origin Origin header.
Actions run on background threads; their progress lives in memory only.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .contracts import config_of, interface_contract, module_files, public_guide
from .errors import RunnerError
from .executors import codex
from .logs import TaskLogs
from .service import Service
from .templates import DEFAULT_IMAGE

ASSETS = Path(__file__).with_name("static")
MAX_FILE_PREVIEW = 128_000
ACTIONS = {"run", "publish", "cancel", "recover", "create-module"}


class Dashboard:
    def __init__(self, project: Path, executors: dict | None = None, codex_status=codex.status):
        self.service = Service(project, executors)
        self.repo, self.store = self.service.repo, self.service.store
        self.logs = TaskLogs(self.repo.state, self.store)
        self.codex_status = codex_status
        self.token = secrets.token_urlsafe(32)
        self.operations: dict[str, dict] = {}
        self.lock = threading.Lock()

    def overview(self) -> dict:
        # Copy operations before reading HEAD, so a module whose creation is reported as
        # completed is also in this response's module list.
        with self.lock:
            operations = [dict(value) for value in self.operations.values()]
        head = self.repo.head()
        files = self.repo.files(head)
        jobs = self.store.all()
        modules = []
        for name, spec in config_of(files)["modules"].items():
            guide = files[public_guide(name)]
            contract = interface_contract(guide, name)
            modules.append({"name": name, "image": spec["image"], "dependencies": spec.get("readableModules", []),
                            "version": contract["version"], "artifacts": contract["artifacts"],
                            "files": [{"path": path, "size": len(f.content)}
                                      for path, f in sorted(module_files(files, name).items())],
                            "guide": guide.content.decode("utf-8", "replace"),
                            "latest": next((job for job in jobs if job["module"] == name), None)})
        return {"project": self.repo.root.name, "path": str(self.repo.root), "head": head,
                "branch": self.repo.branch().removeprefix("refs/heads/"), "modules": modules,
                "jobs": jobs, "operations": operations, "token": self.token,
                "executors": {"codex": self.codex_status()}}

    def file(self, module: str, path: str) -> dict:
        files = self.repo.files(self.repo.head())
        if module not in config_of(files)["modules"]:
            raise RunnerError("Unknown module")
        file = module_files(files, module).get(path)
        if file is None:
            raise RunnerError("File not found")
        return {"path": f"{module}/{path}", "content": file.content[:MAX_FILE_PREVIEW].decode("utf-8", "replace"),
                "truncated": len(file.content) > MAX_FILE_PREVIEW}

    def job(self, job_id: str) -> dict:
        job = self.store.get(job_id)
        logs = [{"name": source["name"], "content": self.logs.page(job_id, source["name"], tail=True)["content"]}
                for source in self.logs.sources(job) if source["name"] != "runner.log"]
        diff = ""
        if job.get("candidateCommit"):
            diff = self.repo.git("diff", "--no-ext-diff", "--no-textconv", "--stat", job["baseCommit"],
                                 job["candidateCommit"]).stdout.decode("utf-8", "replace")
        response = ""
        final = self.logs.folder(job) / "response.txt"
        if final.exists():
            with final.open("rb") as stream:
                stream.seek(max(0, final.stat().st_size - MAX_FILE_PREVIEW))
                response = stream.read().decode("utf-8", "replace")
        return {"job": job, "logs": logs, "diff": diff, "response": response}

    def submit(self, payload: dict) -> dict:
        """Validate an action now; run it on a background thread and track it as an operation."""
        action = payload.get("action")
        if action not in ACTIONS:
            raise RunnerError("Unknown action")
        if action == "run":
            request = self.service.request(payload)
            if request.module not in config_of(self.repo.files(self.repo.head()))["modules"]:
                raise RunnerError("Unknown module")
            if request.backend == codex.CodexExecutor.name and not self.codex_status()["available"]:
                raise RunnerError("本机 Codex CLI 不可用")
            module = request.module
            work = lambda: self.service.run(request)
        elif action == "create-module":
            module = payload.get("module")
            if not isinstance(module, str):
                raise RunnerError("请填写模块名")
            options = {"description": payload.get("description", ""),
                       "image": payload.get("image", DEFAULT_IMAGE),
                       "readable_modules": payload.get("readableModules", []),
                       "expose_to_all": payload.get("exposeToAll", True)}
            work = lambda: self.service.create_module(module, **options)
        else:
            job = self.store.get(payload.get("jobId", ""))
            job_id, module = job["id"], job["module"]
            work = lambda: getattr(self.service, action)(job_id)
        with self.lock:
            if any(o["module"] == module and o["state"] == "running" for o in self.operations.values()):
                raise RunnerError("此模块有正在处理的操作")
            operation = {"id": secrets.token_hex(12), "action": action, "module": module,
                         "state": "running", "createdAt": time.time()}
            self.operations[operation["id"]] = operation
        threading.Thread(target=self._perform, args=(operation, work), daemon=True,
                         name=f"dashboard-{operation['id']}").start()
        return {"operationId": operation["id"]}

    def _perform(self, operation: dict, work) -> None:
        try:
            result = work()
            update = {"state": "completed", "jobId": result["id"]}
        except Exception as exc:
            update = {"state": "failed", "error": str(exc)}
        with self.lock:
            operation.update(update)


SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
                               "frame-ancestors 'none'",
}
ASSET_TYPES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
               "/style.css": ("style.css", "text/css")}


def make_server(project: Path, port: int = 8765, dashboard: Dashboard | None = None) -> ThreadingHTTPServer:
    dashboard = dashboard or Dashboard(project)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status: int, content, content_type: str = "application/json; charset=utf-8"):
            data = json.dumps(content, ensure_ascii=False).encode() if isinstance(content, (dict, list)) else content
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def local_names(self) -> set[str]:
            return {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

        def download_log(self, job_id: str, source: str):
            job, stream = dashboard.logs.open_source(job_id, source)
            with stream:
                stream.seek(0, 2)
                remaining = stream.tell()
                stream.seek(0)
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(remaining))
                self.send_header("Content-Disposition", f'attachment; filename="{job["id"]}-{source}"')
                for name in ("Cache-Control", "X-Content-Type-Options"):
                    self.send_header(name, SECURITY_HEADERS[name])
                self.end_headers()
                while remaining:
                    chunk = stream.read(min(64_000, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

        def do_GET(self):
            if self.headers.get("Host") not in self.local_names():
                self.send(403, {"error": "Local access only"})
                return
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)

            def arg(name: str, default: str = "") -> str:
                return query.get(name, [default])[0]
            try:
                if parsed.path == "/api/overview":
                    self.send(200, dashboard.overview())
                elif parsed.path == "/api/job":
                    self.send(200, dashboard.job(arg("id")))
                elif parsed.path == "/api/file":
                    self.send(200, dashboard.file(arg("module"), arg("path")))
                elif parsed.path == "/api/logs":
                    self.send(200, dashboard.logs.listing(arg("module"), arg("backend"), arg("state"), arg("q")))
                elif parsed.path == "/api/log":
                    self.send(200, dashboard.logs.page(arg("id"), arg("source"), int(arg("offset", "0")),
                                                       int(arg("limit", "64000")), arg("tail", "0") == "1"))
                elif parsed.path == "/api/log-download":
                    self.download_log(arg("id"), arg("source", "runner.log"))
                elif parsed.path in ASSET_TYPES:
                    name, mime = ASSET_TYPES[parsed.path]
                    self.send(200, (ASSETS / name).read_bytes(), mime + "; charset=utf-8")
                else:
                    self.send(404, {"error": "Not found"})
            except (RunnerError, ValueError, OSError) as exc:
                self.send(400, {"error": str(exc)})

        def do_POST(self):
            origin = self.headers.get("Origin")
            allowed = {f"http://{name}" for name in self.local_names()}
            token = self.headers.get("X-Runner-Token", "")
            if self.headers.get("Host") not in self.local_names() or (origin is not None and origin not in allowed) \
                    or not secrets.compare_digest(token, dashboard.token):
                self.send(403, {"error": "Request rejected"})
                return
            if self.path != "/api/actions":
                self.send(404, {"error": "Not found"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 64_000:
                    raise ValueError("Invalid request size")
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError("Expected an object")
                self.send(202, dashboard.submit(payload))
            except (RunnerError, ValueError, OSError) as exc:
                self.send(400, {"error": str(exc)})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(project: Path, port: int = 8765, open_browser: bool = False) -> None:
    server = make_server(project, port)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"Module Runner UI: {url}", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    finally:
        server.server_close()
