"""Add a greeting through the library's HTTP service."""

import requests

BASE = "http://lib.internal"


def add() -> None:
    requests.post(f"{BASE}/v1/greetings", json={})
