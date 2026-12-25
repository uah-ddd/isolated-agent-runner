"""Command line: argparse in, Service calls, JSON out."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .errors import RunnerError
from .service import Service, doctor, init_project
from .volumes import overview


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="module-runner", description="Isolated module tasks with scoped Git publication")
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("doctor", help="Check Git, the agent drives and Claude Code for agents")
    sub.add_parser("workspaces", help="Show the agent drives and which are free")
    ui = sub.add_parser("ui", help="Open the local visual workspace dashboard")
    ui.add_argument("project", type=Path)
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--open", action="store_true", dest="open_browser")
    init = sub.add_parser("init", help="Create a new, managed project in an empty directory")
    init.add_argument("project", type=Path)
    init.add_argument("--modules", nargs="+", default=["identity", "orders"])
    create = sub.add_parser("create-module", help="Add a named module to an existing managed project")
    create.add_argument("project", type=Path)
    create.add_argument("module")
    create.add_argument("--description", default="")
    create.add_argument("--readable", nargs="*", default=[])
    create.add_argument("--private", action="store_true", help="Do not add visibility to existing modules")
    run = sub.add_parser("run", help="Execute a command in an isolated module sandbox")
    run.add_argument("project", type=Path)
    run.add_argument("module")
    task = run.add_mutually_exclusive_group(required=True)
    task.add_argument("--command-file", type=Path, help="JSON array of executable and arguments, run on a free agent drive")
    task.add_argument("--prompt", help="Task for Claude Code on a free agent drive")
    run.add_argument("--model", default="", help="Model for --prompt")
    run.add_argument("--timeout", type=float, help="Seconds (default: 120, or 900 with --prompt)")
    run.add_argument("--input", action="append", default=[], help="Copy an authorized provider:artifact into module inputs")
    run.add_argument("--publish", action="store_true", help="Validate and publish after execution")
    for action, text in (("publish", "Check and publish a ready candidate"),
                         ("recover", "Finish an interrupted publication and release leftover resources"),
                         ("cancel", "Retire a ready candidate without publishing it")):
        command = sub.add_parser(action, help=text)
        command.add_argument("project", type=Path)
        command.add_argument("job_id")
    status = sub.add_parser("status", help="Show one job, or all jobs")
    status.add_argument("project", type=Path)
    status.add_argument("job_id", nargs="?")
    read = sub.add_parser("read", help="Read only a declared public artifact, with a provenance receipt")
    read.add_argument("project", type=Path)
    read.add_argument("caller")
    read.add_argument("artifact", help="provider:artifactId")
    return p


def dispatch(args, executors=None):
    if args.action == "doctor":
        return doctor(executors)
    if args.action == "init":
        return init_project(args.project, args.modules)
    if args.action == "workspaces":
        return overview()
    service = Service(args.project, executors)
    if args.action == "run":
        common = {"module": args.module, "inputs": args.input, "publish": args.publish}
        if args.prompt is not None:
            return service.run(service.request({**common, "backend": "claude-volume", "prompt": args.prompt,
                                                "model": args.model, "timeout": args.timeout or 900}))
        # utf-8-sig: Windows editors often save JSON with a byte order mark.
        command = json.loads(args.command_file.read_text(encoding="utf-8-sig"))
        return service.run(service.request({**common, "backend": "volume", "command": command,
                                            "timeout": args.timeout or 120}))
    if args.action == "create-module":
        return service.create_module(args.module, description=args.description,
                                     readable_modules=args.readable, expose_to_all=not args.private)
    if args.action in {"publish", "recover", "cancel"}:
        return getattr(service, args.action)(args.job_id)
    if args.action == "read":
        return service.read(args.caller, args.artifact)
    return service.status(args.job_id)


def main(argv=None, executors=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = parser().parse_args(None if argv is None else [str(arg) for arg in argv])
    try:
        if args.action == "ui":
            from .web import serve
            serve(args.project, args.port, args.open_browser)
            return 0
        print(json.dumps(dispatch(args, executors), ensure_ascii=False, indent=2))
        return 0
    except (RunnerError, OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('{"error": "Interrupted; inspect status and use recover if necessary"}', file=sys.stderr)
        return 130
