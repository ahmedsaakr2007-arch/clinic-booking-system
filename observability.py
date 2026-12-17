"""observability.py - error reporting that carries the code, not the person.

Copy this file into a project unchanged. The rules it implements are written in
docs/error-tracking.md of ahmedsaakr2007-arch/dev-standards; this file is the
executable half of them.

    where the key comes from   SENTRY_DSN in the host's environment, never the source
    what is collected          the traceback, the route template, the environment
    what is not               request bodies, cookies, headers, query strings,
                              local variables, the user, anything in `extra`
    what is scrubbed again    every breadcrumb, every tag value, every line of
                              source shown beside a frame, by key name and by
                              shape (email, phone, quoted text, a name, Arabic)

The error's own message is withheld, not scrubbed: a message is free text, and
a free text is exactly where a patient's note or a chat line would ride along.
The type, the route and the line that raised are what find the bug; the full
message stays in the host's error log.


With no DSN the module does nothing at all: a test run, a fresh checkout and a
developer's laptop behave exactly as they did before.
"""

from __future__ import annotations

import os
import re

REDACTED = "[redacted]"
WITHHELD = "[withheld]"

_SENSITIVE_KEY = re.compile(
    r"(pass|secret|token|key|auth|cookie|session|credential|signature|"
    r"name|phone|mobile|tel|email|mail|address|street|city|postcode|zip|"
    r"national|ssn|passport|birth|dob|gender|"
    r"message|msg|body|content|text|note|reason|complain|diagnos|"
    r"medic|prescri|treatment|symptom|patient|chat|reply|conversation|"
    r"code|username|user|staff|lookup|contact)",
    re.IGNORECASE,
)

_TEXT_SHAPES = (
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    (re.compile(r"\b[0-9a-fA-F]{32,}\b"), "[token]"),
    (re.compile(r"\b[A-Za-z0-9_\-]{40,}\b"), "[token]"),
    (re.compile(r"\+?\d[\d\s\-()]{6,}\d"), "[number]"),
    (re.compile(r"\"[^\"]{1,80}\"|'[^']{1,80}'|\u00ab[^\u00bb]{1,80}\u00bb"), "[quoted]"),
    (re.compile(r"[\u0600-\u06FF][\u0600-\u06FF\s\u060C\u061B\u061F\u0640\u064B-\u0652]{0,80}"), "[text]"),
    (re.compile(r"\b[A-Z][a-z]{1,20}(?:\s+[A-Z][a-z]{1,20})+\b"), "[name]"),
)

DATA_COLLECTION = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {"request": {"mode": "off"}},
    "http_bodies": [],
    "url_query_params": {"mode": "off"},
    "stack_frame_variables": False,
    "database_query_data": False,
}


def scrub_text(value):
    """Replace anything that looks like an email, a phone number or a token."""
    if not isinstance(value, str):
        return value
    for shape, replacement in _TEXT_SHAPES:
        value = shape.sub(replacement, value)
    return value


def scrub(value, depth=0):
    """Walk a structure and drop every value whose key says it is personal."""
    if depth > 6:
        return REDACTED
    if isinstance(value, dict):
        return {
            k: (REDACTED if _SENSITIVE_KEY.search(str(k)) else scrub(v, depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [scrub(v, depth + 1) for v in value]
    if isinstance(value, str):
        return scrub_text(value)
    return value


def _path_only(url):
    if not isinstance(url, str):
        return url
    return url.split("?", 1)[0].split("#", 1)[0]


def before_breadcrumb(crumb, hint):
    """A breadcrumb keeps where and when; what was said stays behind."""
    if not isinstance(crumb, dict):
        return crumb
    crumb.pop("data", None)
    if "message" in crumb:
        crumb["message"] = REDACTED
    return crumb


def before_send(event, hint):
    """Second net, for anything an integration added after the first one."""
    if not isinstance(event, dict):
        return event

    event.pop("user", None)
    event.pop("extra", None)

    request = event.get("request")
    if isinstance(request, dict):
        event["request"] = {
            "method": request.get("method"),
            "url": _path_only(request.get("url")),
        }

    for key in ("message", "logentry"):
        if key in event:
            event.pop(key)

    exception = event.get("exception")
    if isinstance(exception, dict):
        for value in exception.get("values") or []:
            if not isinstance(value, dict):
                continue
            value["value"] = WITHHELD
            frames = ((value.get("stacktrace") or {}).get("frames")) or []
            for frame in frames:
                if not isinstance(frame, dict):
                    continue
                frame.pop("vars", None)
                for key in ("context_line", "abs_path"):
                    if key in frame:
                        frame[key] = scrub_text(frame[key])
                for key in ("pre_context", "post_context"):
                    if isinstance(frame.get(key), list):
                        frame[key] = [scrub_text(line) for line in frame[key]]

    tags = event.get("tags")
    if isinstance(tags, dict):
        event["tags"] = {k: scrub_text(v) for k, v in tags.items()}

    crumbs = (event.get("breadcrumbs") or {}).get("values")
    if isinstance(crumbs, list):
        event["breadcrumbs"]["values"] = [before_breadcrumb(c, {}) for c in crumbs]

    return event


def init_app(app=None, dsn=None, environment=None, release=None, transport=None):
    """Start error reporting when the host set a DSN. Returns True when it did.

    A failure here never stops the app: the worst outcome is that errors are not
    reported, never that the site is down because the reporter could not start.
    """
    if dsn is None:
        dsn = os.environ.get("SENTRY_DSN", "")
    dsn = (dsn or "").strip()
    if not dsn:
        return False

    try:
        import sentry_sdk
        from sentry_sdk.integrations.flask import FlaskIntegration
    except Exception:
        if app is not None:
            app.logger.warning("SENTRY_DSN is set but sentry-sdk is not installed; "
                               "errors are not being reported")
        return False

    try:
        sentry_sdk.init(
            dsn=dsn,
            environment=environment or os.environ.get("SENTRY_ENVIRONMENT") or "production",
            release=release or os.environ.get("SENTRY_RELEASE") or None,
            integrations=[FlaskIntegration()],
            data_collection=DATA_COLLECTION,
            max_request_body_size="never",
            traces_sample_rate=0.0,
            before_send=before_send,
            before_breadcrumb=before_breadcrumb,
            transport=transport,
        )
    except Exception:
        if app is not None:
            app.logger.exception("error reporting could not start; the app carries on without it")
        return False

    if app is not None:
        app.logger.info("error reporting is on")
    return True
