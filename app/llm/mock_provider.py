"""Offline provider for local demos."""

import httpx

from app.schemas import HintResult


def mock_completion(request: httpx.Request) -> httpx.Response:
    hint = HintResult(
        hint="What do you already know, and how could it help you take the first step?"
    )
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"content": hint.model_dump_json()},
                }
            ]
        },
    )
