import asyncio
from datetime import UTC, datetime, timedelta
import json
import socket

from aiohttp import ClientSession, web
import pytest

from integrations.home_assistant.custom_components.blackwatch_health import client


def snapshot(now):
    return {
        "schema_version": 1, "overall_health": "HEALTHY", "freshness": "current",
        "ttl_seconds": 900, "last_successful_collection": now.isoformat(),
        "evidence_expires_at": (now + timedelta(seconds=900)).isoformat(),
        "dns_healthy": 1, "dns_expected": 1,
        "dns_probes_successful": 4, "dns_probes_expected": 4,
        "disk_highest_percent": 50, "pbs_health": "HEALTHY",
        "active_critical": 0, "active_warning": 0,
    }


@pytest.mark.parametrize("mutations", [
    {"schema_version": 2}, {"pbs_health": "UNKNOWN"}, {"freshness": "incomplete"},
    {"dns_healthy": True}, {"dns_probes_successful": 3}, {"evidence_expires_at": None},
    {"disk_highest_percent": float("nan")}, {"active_warning": None}, {"ttl_seconds": 3600},
])
def test_invalid_payload_never_healthy(mutations):
    now = datetime.now(UTC)
    with pytest.raises(client.SnapshotError):
        client.validate(json.dumps(snapshot(now) | mutations), now)


def test_incomplete_and_expiring_evidence():
    now = datetime.now(UTC)
    current = snapshot(now)
    assert client.validate(json.dumps(current), now)["overall_health"] == "HEALTHY"
    almost_stale = client.validate(json.dumps(current), now + timedelta(seconds=840))
    assert almost_stale["overall_health"] == "UNKNOWN"
    assert almost_stale["disk_highest_percent"] is None
    incomplete = current | {"overall_health": "UNKNOWN", "freshness": "incomplete",
                            "dns_healthy": None, "pbs_health": "UNKNOWN"}
    assert client.validate(json.dumps(incomplete), now)["overall_health"] == "UNKNOWN"


def test_transport_errors_and_recovery(monkeypatch):
    monkeypatch.setattr(client, "TIMEOUT_SECONDS", 0.1)
    credential = "a" * 64

    async def exercise():
        state = {"mode": "healthy", "redirects": 0}

        async def handler(request):
            assert request.headers["Authorization"] == f"Bearer {credential}"
            mode = state["mode"]
            if mode == "timeout":
                await asyncio.sleep(0.2)
            if mode == "redirect":
                raise web.HTTPFound("/redirect")
            if mode == "oversize":
                return web.Response(body=b" " * 4097, content_type="application/json")
            if mode == "malformed":
                return web.Response(text="{", content_type="application/json")
            if type(mode) is int:
                return web.Response(status=mode)
            return web.json_response(snapshot(datetime.now(UTC)))

        async def redirect(_request):
            state["redirects"] += 1
            return web.Response()

        app = web.Application()
        app.router.add_get(client.ENDPOINT, handler)
        app.router.add_get("/redirect", redirect)
        runner = web.AppRunner(app)
        await runner.setup()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            site = web.SockSite(runner, listener)
            await site.start()
            url = f"http://127.0.0.1:{port}{client.ENDPOINT}"
            async with ClientSession() as session:
                for mode in (401, 403, 429, 503, "timeout", "redirect", "malformed", "oversize"):
                    state["mode"] = mode
                    with pytest.raises(client.SnapshotError) as error:
                        await client.fetch(session, url, credential)
                    assert credential not in str(error.value)
                assert state["redirects"] == 0
                state["mode"] = "healthy"
                assert (await client.fetch(session, url, credential))["overall_health"] == "HEALTHY"
                await runner.cleanup()
                with pytest.raises(client.SnapshotError, match="unreachable"):
                    await client.fetch(session, url, credential)

    asyncio.run(exercise())


@pytest.mark.parametrize("origin", ["http://himp", "https://a@himp", "https://himp/path", "https://himp?secret=a"])
def test_credential_only_sent_to_configured_tls_origin(origin):
    with pytest.raises(ValueError):
        client.endpoint(origin)
    assert client.endpoint("https://himp/") == "https://himp" + client.ENDPOINT
