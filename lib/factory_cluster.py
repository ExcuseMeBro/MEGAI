"""Loopback project reservations for independently supervised Pi Factory hosts."""

import argparse
import fcntl
import hmac
import json
import os
import re
import tempfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
TOKEN = re.compile(r"[a-f0-9]{64}")
CLAIM = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def directory_sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Reservations:
    def __init__(self, state):
        self.state = state
        self.mutex = Lock()

    def change(self, method, project, worker, claim):
        path = self.state / f"{project}.json"
        owner = {"worker": worker, "claim": claim}
        with self.mutex:
            try:
                existing = json.loads(path.read_text())
            except FileNotFoundError:
                existing = None
            else:
                if not valid_owner(existing):
                    raise ValueError("Invalid reservation state")
                if existing != owner:
                    return HTTPStatus.CONFLICT
            if method == "DELETE":
                if existing is not None:
                    path.unlink()
                directory_sync(self.state)
                return HTTPStatus.NO_CONTENT
            if existing is None:
                with tempfile.NamedTemporaryFile(
                    dir=self.state, delete=False
                ) as handle:
                    pending = Path(handle.name)
                    try:
                        handle.write(json.dumps(owner).encode())
                        handle.flush()
                        os.fsync(handle.fileno())
                        pending.replace(path)
                    finally:
                        pending.unlink(missing_ok=True)
            directory_sync(self.state)
            return HTTPStatus.NO_CONTENT


def valid_owner(owner):
    return (
        isinstance(owner, dict)
        and set(owner) == {"worker", "claim"}
        and isinstance(owner["worker"], str)
        and SLUG.fullmatch(owner["worker"])
        and isinstance(owner["claim"], str)
        and CLAIM.fullmatch(owner["claim"])
    )


def workers_from(path):
    workers = json.loads(path.read_text())
    if not isinstance(workers, dict) or not workers:
        raise ValueError("Worker configuration is empty or invalid")
    seen_tokens = set()
    for name, worker in workers.items():
        if (
            not SLUG.fullmatch(name)
            or not isinstance(worker, dict)
            or not isinstance(worker.get("token"), str)
            or not TOKEN.fullmatch(worker["token"])
            or worker["token"] in seen_tokens
            or not isinstance(worker.get("projects"), list)
            or not worker["projects"]
            or not all(
                isinstance(project, str) and SLUG.fullmatch(project)
                for project in worker["projects"]
            )
        ):
            raise ValueError("Invalid worker identity, token or project list")
        seen_tokens.add(worker["token"])
    return workers


def handler_for(workers, reservations):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def log_message(self, *_args):
            pass

        def change(self):
            project = self.path.removeprefix("/locks/")
            worker = self.headers.get("X-Factory-Worker", "")
            claim = self.headers.get("X-Factory-Claim", "")
            entry = workers.get(worker)
            token = self.headers.get("Authorization", "").removeprefix("Bearer ")
            status = HTTPStatus.FORBIDDEN
            if (
                self.path == f"/locks/{project}"
                and SLUG.fullmatch(project)
                and CLAIM.fullmatch(claim)
                and entry
                and project in entry["projects"]
                and TOKEN.fullmatch(token)
                and hmac.compare_digest(
                    self.headers["Authorization"], f"Bearer {entry['token']}"
                )
            ):
                try:
                    status = reservations.change(self.command, project, worker, claim)
                except (OSError, ValueError):
                    status = HTTPStatus.INTERNAL_SERVER_ERROR
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_PUT = change
        do_DELETE = change

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--workers", required=True, type=Path)
    serve.add_argument("--port", required=True, type=int)
    recover = commands.add_parser("release-stopped")
    recover.add_argument("project")
    recover.add_argument("worker")
    recover.add_argument("claim")
    args = parser.parse_args()
    args.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.state.is_symlink() or args.state.stat().st_mode & 0o077:
        parser.error("Reservation state must be a private directory")
    with (args.state / ".coordinator").open("a") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Another coordinator is using this reservation directory")
        reservations = Reservations(args.state)
        if args.command == "serve":
            if not 0 <= args.port <= 65535:
                parser.error("Invalid port")
            workers = workers_from(args.workers)
            with ThreadingHTTPServer(
                ("127.0.0.1", args.port), handler_for(workers, reservations)
            ) as server:
                print(server.server_port, flush=True)
                server.serve_forever()
        else:
            if not SLUG.fullmatch(args.project) or not valid_owner(
                {"worker": args.worker, "claim": args.claim}
            ):
                parser.error("Invalid reservation identity")
            if (
                reservations.change("DELETE", args.project, args.worker, args.claim)
                != HTTPStatus.NO_CONTENT
            ):
                parser.error("Reservation has a different owner")


if __name__ == "__main__":
    main()
