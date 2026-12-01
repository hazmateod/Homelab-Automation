"""The standalone, read-only BlackWatch machine endpoint."""

import hashlib
import hmac
import os
from pathlib import Path
import re
import sqlite3
import stat
from threading import Lock
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg import Error as PostgreSQLError

from himp.services.blackwatch_health import empty_summary, read_blackwatch_health

router = APIRouter(include_in_schema=False)
CACHE_HEADERS = {"Cache-Control": "no-store"}
TOKEN = re.compile(r"[0-9a-f]{64}")
_RATE_LOCK = Lock()
_COLLECTION_LOCK = Lock()
_REQUEST_INTERVAL = 1.0
_last_request = float("-inf")


def configured_digests(filename):
    fd = os.open(Path(filename), os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                or info.st_uid not in {0, os.geteuid()}):
            raise ValueError("Unsafe credential file")
        raw = stream.read(131)
    lines = raw.decode("ascii").splitlines()
    if len(raw) > 130 or not 1 <= len(lines) <= 2 or not all(TOKEN.fullmatch(line) for line in lines):
        raise ValueError("Invalid credential file")
    return lines


def require_blackwatch_credential(request: Request):
    filename = os.getenv("HIMP_BLACKWATCH_TOKEN_FILE")
    if not filename:
        raise HTTPException(404, headers=CACHE_HEADERS)
    challenge = {**CACHE_HEADERS, "WWW-Authenticate": "Bearer"}
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        raise HTTPException(401, "Machine credential required", headers=challenge)
    scheme, _, token = headers[0].partition(" ")
    if scheme.lower() != "bearer" or not TOKEN.fullmatch(token):
        raise HTTPException(401, "Machine credential required", headers=challenge)
    try:
        digests = configured_digests(filename)
    except (OSError, ValueError):
        raise HTTPException(503, "Machine authentication unavailable", headers=CACHE_HEADERS) from None
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    if not sum(hmac.compare_digest(digest, expected) for expected in digests):
        raise HTTPException(401, "Invalid machine credential", headers=challenge)

    # One successful admission per second per worker, shared across rotated keys.
    global _last_request
    with _RATE_LOCK:
        now = monotonic()
        if now - _last_request < _REQUEST_INTERVAL:
            raise HTTPException(429, "Poll rate exceeded", headers={**CACHE_HEADERS, "Retry-After": "1"})
        _last_request = now


@router.get("/api/v1/integrations/blackwatch/health", dependencies=[Depends(require_blackwatch_credential)])
def get_blackwatch_health():
    if not _COLLECTION_LOCK.acquire(blocking=False):
        return JSONResponse(empty_summary(None, "unavailable"), status_code=503,
                            headers=CACHE_HEADERS)
    try:
        summary = read_blackwatch_health()
    except (PostgreSQLError, sqlite3.Error, OSError, ValueError, TypeError, KeyError,
            AttributeError, OverflowError, RecursionError):
        return JSONResponse(empty_summary(None, "unavailable"), status_code=503, headers=CACHE_HEADERS)
    finally:
        _COLLECTION_LOCK.release()
    return JSONResponse(summary, headers=CACHE_HEADERS)
