"""Apply shared provider budgets to the keyless-sign-in public preview."""

import os
from collections import defaultdict, deque
from threading import Lock
from time import monotonic

from fastapi import HTTPException

calls = defaultdict(deque)
lock = Lock()


def reserve_preview_call(service, per_minute):
    if os.environ.get("SONIC_PREVIEW_LIMITS") != "1":
        return
    with lock:
        window = calls[service]
        current = monotonic()
        while window and window[0] + 60 <= current:
            window.popleft()
        if len(window) >= per_minute:
            raise HTTPException(429, "The voice service is busy. Try again shortly.")
        window.append(current)
