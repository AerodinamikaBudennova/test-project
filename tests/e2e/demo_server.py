"""Run HintWise on a temporary loopback port with a scripted provider."""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from threading import Event
from unittest.mock import patch

import httpx
import uvicorn


def run_server(scenario: str):
    from main import app

    directory = Path.cwd()
    calls = directory / "calls.jsonl"
    attempts = 0

    def provider(self, request):
        nonlocal attempts
        attempts += 1
        status = 200
        if scenario == "recover":
            status = {1: 503, 2: 429}.get(attempts, 200)
        elif scenario == "exhaust":
            status = 503

        with calls.open("a") as log:
            log.write(
                json.dumps(
                    {
                        "messages": json.loads(request.content)["messages"],
                        "correlation_id": request.headers["X-Correlation-ID"],
                        "status": "blocked" if scenario == "block" else status,
                    }
                )
                + "\n"
            )

        if scenario == "block":
            Event().wait(60)
            raise httpx.ReadTimeout("Demo worker was not stopped")
        if status != 200:
            return httpx.Response(
                status,
                json={
                    "error": {
                        "code": "rate_limit_exceeded"
                        if status == 429
                        else "unavailable"
                    }
                },
            )
        content = json.dumps(
            {"hint": "Which operation would undo the +5 on both sides?"}
        )
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": content}}]
            },
        )

    with (
        socket.socket() as sock,
        patch.object(httpx.HTTPTransport, "handle_request", provider),
    ):
        sock.bind(("127.0.0.1", 0))
        (directory / "port").write_text(str(sock.getsockname()[1]))
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False)
        )
        server.run(sockets=[sock])


if __name__ == "__main__":
    scenario = os.getenv("DEMO_SCENARIO")
    if scenario:
        run_server(scenario)
    else:
        raise SystemExit(
            subprocess.call(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    "-s",
                    "tests/e2e/test_failure_demo.py",
                ],
                cwd=Path(__file__).resolve().parents[2],
            )
        )
