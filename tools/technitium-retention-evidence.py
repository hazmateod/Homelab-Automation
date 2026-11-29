#!/usr/bin/env python3
"""Run a pinned retention program and publish bounded, durable execution evidence."""

import argparse
from contextlib import ExitStack
from datetime import UTC, datetime
import fcntl
from hashlib import sha256
import json
import os
import secrets
import signal
import stat
import subprocess


def trusted(info, kind):
    if not kind(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("untrusted retention path")


def directory(path, stack):
    if not path.startswith("/") or any(part in ("", ".", "..") for part in path[1:].split("/")):
        raise ValueError("invalid retention path")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    stack.callback(os.close, fd)
    for part in path[1:].split("/"):
        fd = os.open(part, flags, dir_fd=fd)
        stack.callback(os.close, fd)
        trusted(os.fstat(fd), stat.S_ISDIR)
    return fd


def read_file(dirname, name, limit):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dirname)
    try:
        trusted(os.fstat(fd), stat.S_ISREG)
        with os.fdopen(os.dup(fd), "rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("retention record exceeds limit")
        return data
    finally:
        os.close(fd)


def write_status(dirname, record):
    name = ".status-" + secrets.token_hex(12)
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=dirname)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.rename(name, "status.json", src_dir_fd=dirname, dst_dir_fd=dirname)
        os.fsync(dirname)
    finally:
        try:
            os.unlink(name, dir_fd=dirname)
        except FileNotFoundError:
            pass


def load_status(dirname):
    try:
        record = json.loads(read_file(dirname, "status.json", 16384))
    except FileNotFoundError:
        return {"version": 1, "attempts": [], "last_success": None}
    if type(record) is not dict or record.get("version") != 1:
        raise ValueError("invalid retention record version")
    rows = record["attempts"]
    if type(rows) is not list or len(rows) > 15:
        raise ValueError("invalid retention history")
    success = record["last_success"]
    for row in [*rows, *([success] if success is not None else [])]:
        if type(row) is not dict or type(row.get("started_at")) is not str:
            raise ValueError("invalid retention attempt")
        started = datetime.fromisoformat(row["started_at"])
        if started.utcoffset() is None:
            raise ValueError("retention attempt timezone missing")
        code = row.get("exit_code")
        status = row.get("status")
        if status == "running" and row is not success and code is None and row.get("completed_at") is None:
            continue
        if type(code) is not int or status != ("success" if code == 0 else "failed"):
            raise ValueError("invalid retention outcome")
        if datetime.fromisoformat(row["completed_at"]) < started:
            raise ValueError("invalid retention timestamps")
        if row is success and code != 0:
            raise ValueError("invalid retention success")
    if rows and rows[-1].get("status") == "success" and rows[-1] != success:
        raise ValueError("inconsistent retention success")
    return record


def run(dirname, program, expected):
    lock = os.open("lock", os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                   0o600, dir_fd=dirname)
    try:
        trusted(os.fstat(lock), stat.S_ISREG)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        old = load_status(dirname)
        started = datetime.now(UTC).isoformat()
        history = old["attempts"][-14:]
        attempt = {"started_at": started, "completed_at": None, "exit_code": None,
                   "status": "running", "program_sha256": sha256(program).hexdigest()}
        old["attempts"] = [*history, attempt]
        write_status(dirname, old)
        code = 126
        if attempt["program_sha256"] == expected:
            try:
                with subprocess.Popen(
                    ["/bin/sh", "-s"], stdin=subprocess.PIPE, start_new_session=True,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    cwd="/", env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
                ) as process:
                    try:
                        process.communicate(program, timeout=600)
                        code = process.returncode
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait()
                        code = 124
            except OSError:
                code = 126
        attempt.update(completed_at=datetime.now(UTC).isoformat(), exit_code=code,
                       status="success" if code == 0 else "failed")
        if code == 0:
            old["last_success"] = dict(attempt)
        write_status(dirname, old)
        return code if code >= 0 else 1
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["read", "run"])
    parser.add_argument("--state", default="/var/lib/himp-retention")
    parser.add_argument("--program", default="/usr/local/libexec/technitium-log-retention")
    parser.add_argument("--sha256")
    args = parser.parse_args()
    try:
        with ExitStack() as stack:
            state = directory(args.state, stack)
            parent, _, name = args.program.rpartition("/")
            program = read_file(directory(parent, stack), name, 65536)
            if args.mode == "read":
                evidence = json.loads(read_file(state, "status.json", 16384))
                evidence["current_program_sha256"] = sha256(program).hexdigest()
                cron = directory("/etc/cron.daily", stack)
                try:
                    wrapper = read_file(cron, "technitium-log-retention", 65536)
                    evidence["current_wrapper_sha256"] = sha256(wrapper).hexdigest()
                except FileNotFoundError:
                    evidence["current_wrapper_sha256"] = None
                print(json.dumps(evidence))
                return 0
            return run(state, program, args.sha256)
    except (ValueError, TypeError, KeyError, OSError):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
