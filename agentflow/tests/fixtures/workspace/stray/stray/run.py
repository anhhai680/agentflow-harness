"""Imports a same-named module with no dependency on the package that offers it."""

import toylib.greet
import requests

BASE = "http://lib.internal"
n = 1

print(toylib.greet)
requests.get(f"{BASE}/v1/greetings/{n}")
