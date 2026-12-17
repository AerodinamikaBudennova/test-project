"""Run with python -m pytest -q -s tests/e2e to see the failure scenarios."""

import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
MESSAGE = {"message": "Solve 2x + 5 = 15."}


def calls(directory):
    path = directory / "calls.jsonl"
    return (
        [json.loads(line) for line in path.read_text().splitlines()]
        if path.exists()
        else []
    )


def rows(directory):
    path = directory / "db" / "demo.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return db.execute("SELECT * FROM requests").fetchall()


@contextmanager
def server(directory, scenario):
    database = directory / "db" / "demo.sqlite3"
    database.parent.mkdir(exist_ok=True)
    port = directory / "port"
    port.unlink(missing_ok=True)
    env = dict(
        os.environ,
        PYTHONPATH=str(ROOT),
        DATABASE_PATH=str(database),
        OPENAI_API_KEY="demo-only",
        OPENAI_MODEL="mock",
        DEMO_SCENARIO=scenario,
        MAX_ATTEMPTS="3",
        INITIAL_RETRY_DELAY="0.05",
        MAX_RETRY_DELAY="0.1",
        GENERATION_DEADLINE="30",
        REQUEST_TIMEOUT="30",
    )
    log = directory / "server.log"
    with log.open("a") as output:
        log_start = output.tell()
        process = subprocess.Popen(
            [
                sys.executable,
                "-u",
                str(Path(__file__).with_name("demo_server.py").resolve()),
            ],
            cwd=directory,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail(log.read_text())
                if port.exists() and port.read_text():
                    url = f"http://127.0.0.1:{port.read_text()}"
                    try:
                        if httpx.get(
                            url + "/metrics", trust_env=False, timeout=0.5
                        ).is_success:
                            break
                    except httpx.TransportError:
                        pass
                time.sleep(0.05)
            else:
                pytest.fail("Startup timed out. " + log.read_text())
            with httpx.Client(
                base_url=url,
                timeout=12,
                trust_env=False,
                headers={"X-Correlation-ID": "demo-" + scenario},
            ) as api:
                yield api, process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            with log.open() as saved_log:
                saved_log.seek(log_start)
                print(f"\nApplication logs ({scenario})")
                print(saved_log.read(), end="")


@pytest.mark.parametrize(
    "scenario,statuses,code,state",
    [
        ("recover", [503, 429, 200], 200, "completed"),
        ("exhaust", [503, 503, 503], 502, "failed"),
    ],
)
def test_provider_retries(tmp_path, scenario, statuses, code, state):
    with server(tmp_path, scenario) as (api, _):
        response = api.post("/process", json=MESSAGE)
        assert response.status_code == code
        attempts = calls(tmp_path)
        assert [x["status"] for x in attempts] == statuses
        assert all(x["messages"] == attempts[0]["messages"] for x in attempts)
        assert {x["correlation_id"] for x in attempts} == {"demo-" + scenario}
        (row,) = rows(tmp_path)
        assert row["status"] == state
        body = response.json()
        request_id = body["metadata"]["request_id"] if code == 200 else body["request_id"]
        assert request_id == row["request_id"]
        saved = api.get("/requests/" + request_id).json()
        assert saved["status"] == state
        if code == 200:
            assert saved["result"] == response.json()["result"]
            assert saved["metadata"] == response.json()["metadata"]
        else:
            assert saved["error"] == "generation_failed"
            assert row["output"] is None
        print(
            f"\nProvider {' -> '.join(map(str, statuses))} | POST {code} | SQLite: 1 {state} request"
        )


def test_database_unavailable(tmp_path):
    with server(tmp_path, "normal") as (api, _):
        database_dir = tmp_path / "db"
        offline = database_dir.rename(tmp_path / "offline")
        try:
            response = api.post("/process", json=MESSAGE)
            assert response.status_code == 500
            assert response.json() == {"detail": "Internal server error"}
            assert calls(tmp_path) == []
        finally:
            offline.rename(database_dir)
        assert rows(tmp_path) == []
        print("\nSQLite unavailable | POST 500 | 0 provider calls, 0 saved requests")
        assert api.post("/process", json=MESSAGE).status_code == 200
        assert len(calls(tmp_path)) == 1
        assert rows(tmp_path)[0]["status"] == "completed"
        print("SQLite restored | New POST 200 | 1 completed request")


def test_crash_and_restart(tmp_path):
    with server(tmp_path, "block") as (api, process):
        accepted = api.post("/process", json=MESSAGE)
        assert accepted.status_code == 202
        request_id = accepted.json()["request_id"]
        location = accepted.headers["location"]
        assert location == f"/requests/{request_id}"
        assert api.get(location).json() == accepted.json()
        assert calls(tmp_path)[0]["status"] == "blocked"
        print(f"\nProvider blocked | POST 202 | {request_id} processing")
        process.kill()
        process.wait(timeout=5)

    (pending,) = rows(tmp_path)
    assert pending["status"] == "processing" and pending["output"] is None
    assert pending["request_id"] == request_id
    print("Server stopped abruptly | SQLite retains the unfinished request")
    with server(tmp_path, "normal") as (api, _):
        deadline = time.monotonic() + 5
        while True:
            result = api.get(location).json()
            if result["status"] != "processing":
                break
            assert time.monotonic() < deadline, "Recovery timed out"
            time.sleep(0.05)
        assert result["status"] == "completed"
        assert result["metadata"] == {
            "request_id": request_id,
            "prompt_version": pending["prompt_version"],
        }
        assert api.get(location).json() == result
        first, replay = calls(tmp_path)
        assert first["messages"] == replay["messages"]
        (completed,) = rows(tmp_path)
        assert completed["status"] == "completed"
        assert json.loads(completed["output"]) == result["result"]
        print(
            f"Restarted | GET 200 | {request_id} completed | 2 provider calls, 1 saved result"
        )
        print(result["result"]["hint"])
