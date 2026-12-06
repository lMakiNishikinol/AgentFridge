"""Real TCP/Uvicorn + PostgreSQL regression for streams; no TestClient buffering assumptions."""

import json
import os
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from app.core.config import BACKEND_ROOT
from app.core.security import new_id
from app.jobs.models import Job
from tests.conftest import ORIGIN

pytestmark = pytest.mark.postgres


@pytest.fixture
def live_server(postgres_settings, identities):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    environment = {
        **os.environ,
        "AF_DATABASE_URL": postgres_settings.database_url.get_secret_value(),
        "AF_ENV": "test",
        "AF_SSE_POLL_SECONDS": "0.1",
        "AF_SSE_MAX_CONNECTION_SECONDS": "3",
        "AF_SSE_MAX_CONNECTIONS": "2",
    }
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
        ],
        cwd=BACKEND_ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        with httpx.Client(base_url=base_url, timeout=2) as client:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail("The isolated Uvicorn process exited during startup")
                try:
                    if client.get("/readyz").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("The isolated Uvicorn process did not become ready")
        yield base_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def consume(base_url, token, ready):
    events = []
    event_name, payload = None, None
    with (
        httpx.Client(
            base_url=base_url, cookies={"agentfridge_session": token}, timeout=8
        ) as client,
        client.stream("GET", "/api/v1/updates") as response,
    ):
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_name = line[7:]
            elif line.startswith("data: "):
                payload = json.loads(line[6:])
            elif line == "" and event_name is not None:
                events.append((event_name, payload))
                ready.set()
                event_name, payload = None, None
    return events


def test_two_live_sse_clients_observe_database_changes_with_household_isolation(
    live_server, database, identities, credentials
):
    with (
        httpx.Client(base_url=live_server, timeout=8) as alice,
        httpx.Client(base_url=live_server, timeout=8) as bob,
    ):
        session_data = None
        for client, account in ((alice, "alice"), (bob, "bob")):
            response = client.post(
                "/api/v1/session",
                headers={"Origin": ORIGIN},
                json={"account": account, "password": credentials[0]},
            )
            assert response.status_code == 201
            if account == "alice":
                session_data = response.json()["data"]
        assert alice.get("/api/v1/inventory").status_code == 200
        assert httpx.get(live_server + "/api/v1/updates").status_code == 401
        alice_ready, bob_ready = threading.Event(), threading.Event()
        task_id = new_id("job_smoke")
        with ThreadPoolExecutor(max_workers=2) as executor:
            a_stream = executor.submit(
                consume, live_server, alice.cookies.get("agentfridge_session"), alice_ready
            )
            b_stream = executor.submit(
                consume, live_server, bob.cookies.get("agentfridge_session"), bob_ready
            )
            assert alice_ready.wait(5) and bob_ready.wait(5)
            # A third connection is rejected BEFORE SSE response headers are committed.
            rejected = alice.get("/api/v1/updates")
            assert rejected.status_code == 429
            assert rejected.headers["retry-after"] == "5"
            assert rejected.json()["error"]["code"] == "RATE_LIMITED"
            with database.begin() as db:
                db.add(
                    Job(
                        id=task_id,
                        household_id=identities["first"],
                        request_id="req_live_smoke",
                        kind="scaffold_smoke",
                        dedupe_key=new_id("smoke"),
                        state="failed",
                        error={
                            "code": "UPSTREAM_UNAVAILABLE",
                            "message": "隔离测试状态，无云端调用",
                        },
                    )
                )
            a_events = a_stream.result(timeout=8)
            b_events = b_stream.result(timeout=8)
        assert any(name == "task.updated" and data["task_id"] == task_id for name, data in a_events)
        assert not any(name == "task.updated" for name, _ in b_events)
        response = alice.get(f"/api/v1/tasks/{task_id}")
        assert response.json()["ok"] is True and response.json()["data"]["state"] == "failed"
        assert bob.get(f"/api/v1/tasks/{task_id}").status_code == 404
        old_token = alice.cookies.get("agentfridge_session")
        assert (
            alice.post(
                "/api/v1/session/logout",
                headers={"Origin": ORIGIN, "X-CSRF-Token": session_data["csrf_token"]},
            ).status_code
            == 200
        )
        assert (
            httpx.get(
                live_server + "/api/v1/updates", cookies={"agentfridge_session": old_token}
            ).status_code
            == 401
        )
