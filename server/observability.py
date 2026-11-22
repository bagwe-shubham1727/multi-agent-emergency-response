"""Sentry error reporting, on only when ``SENTRY_DSN`` is set, with visitor keys scrubbed."""

from __future__ import annotations

import json
import os
import re
from typing import Any

import sentry_sdk
from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber

OPENAI_KEY = re.compile(r"sk-[A-Za-z0-9_\-]{20,}")


def redact_keys(event: dict[str, Any], _hint: Any = None) -> dict[str, Any]:
    """Last line of defence: no OpenAI key may leave in an event, wherever it ended up."""
    text = json.dumps(event, default=str)
    return json.loads(OPENAI_KEY.sub("[redacted openai key]", text)) if OPENAI_KEY.search(text) else event


def init() -> bool:
    dsn = os.environ.get("SENTRY_DSN")
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=os.environ.get("VERCEL_ENV", "local"),
        release=os.environ.get("VERCEL_GIT_COMMIT_SHA"),
        send_default_pii=False,
        traces_sample_rate=0.1,
        event_scrubber=EventScrubber(denylist=[*DEFAULT_DENYLIST, "x-openai-key", "x_openai_key"]),
        before_send=redact_keys,
        before_send_transaction=redact_keys,
    )
    return True
