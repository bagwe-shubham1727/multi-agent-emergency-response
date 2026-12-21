"""Sentry error reporting, on only when ``SENTRY_DSN`` is set, with visitor keys scrubbed."""

from __future__ import annotations

import json
import os
import re

import sentry_sdk
from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber
from sentry_sdk.types import Event, Hint

OPENAI_KEY = re.compile(r"sk-[A-Za-z0-9_\-]{20,}")
URL_USERINFO = re.compile(r"(\w+://)[^/\s:@\"]+:[^/\s@\"]+@")
SECRET_ENV = (
    "DATABASE_URL",
    "DATABASE_URL_UNPOOLED",
    "POSTGRES_URL",
    "KV_REST_API_TOKEN",
    "KV_REST_API_READ_ONLY_TOKEN",
    "KV_URL",
    "REDIS_URL",
    "BLOB_READ_WRITE_TOKEN",
    "SENTRY_DSN",
    "INTERNAL_API_SECRET",
)


def redact_keys(event: Event, _hint: Hint | None = None) -> Event:
    """Last line of defence: no visitor key, store credential or URL password leaves in an event."""
    text = json.dumps(event, default=str)
    clean = OPENAI_KEY.sub("[redacted openai key]", text)
    for name in SECRET_ENV:
        if value := os.environ.get(name):
            clean = clean.replace(json.dumps(value)[1:-1], f"[redacted {name}]")
    clean = URL_USERINFO.sub(r"\1[redacted]@", clean)
    return event if clean == text else json.loads(clean)


def init() -> bool:
    dsn = os.environ.get("SENTRY_DSN")
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=os.environ.get("VERCEL_ENV", "local"),
        release=os.environ.get("VERCEL_GIT_COMMIT_SHA"),
        send_default_pii=False,
        include_local_variables=False,  # frame locals can hold the DB URL or a visitor's key
        traces_sample_rate=0.1,
        event_scrubber=EventScrubber(
            denylist=[*DEFAULT_DENYLIST, "x-openai-key", "x_openai_key", "conninfo", "dsn", "url"]
        ),
        before_send=redact_keys,
        before_send_transaction=redact_keys,
    )
    return True
