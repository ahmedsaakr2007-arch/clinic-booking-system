"""What error reporting is allowed to carry, and what it must leave behind.

These are the tests that fail if the protection is removed: a patient's name, a
phone number, a booking code or a chat message reaching the dashboard, or the
reporter starting up without a key the host deliberately did not set.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import observability

from sentry_sdk.transport import Transport


class CaptureTransport(Transport):
    """Collects envelopes in memory so a test can read exactly what was sent."""

    def __init__(self, options=None):
        super().__init__(options)
        self.envelopes = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope)


LEAKS = ["Ahmed Sakr", "01012345678", "ahmed@example.com", "صداع شديد",
         "my chest hurts", "ABC123", "secret-token-value"]


def leaky_event():
    return {
        "event_id": "a" * 32,
        "level": "error",
        "user": {"id": 7, "username": "ahmed", "email": "ahmed@example.com",
                 "ip_address": "41.32.1.2"},
        "request": {
            "method": "POST",
            "url": "https://sakrclinic.pythonanywhere.com/book?code=ABC123",
            "query_string": "code=ABC123",
            "data": {"patient_name": "Ahmed Sakr", "phone": "01012345678",
                     "note": "my chest hurts"},
            "cookies": {"session": "secret-token-value"},
            "headers": {"Cookie": "session=secret-token-value",
                        "Authorization": "Bearer secret-token-value"},
        },
        "extra": {"patient": {"name": "Ahmed Sakr", "phone": "01012345678"}},
        "tags": {"route": "/book", "patient_phone": "01012345678"},
        "breadcrumbs": {"values": [
            {"category": "query", "message": "SELECT * FROM patients",
             "data": {"params": ["Ahmed Sakr", "01012345678"]}},
            {"category": "log", "message": "chat message: my chest hurts"},
        ]},
        "exception": {"values": [{
            "type": "ValueError",
            "value": "no slot for Ahmed Sakr (01012345678, ahmed@example.com) صداع شديد",
            "stacktrace": {"frames": [
                {"filename": "app.py", "function": "book", "lineno": 120,
                 "context_line": "slot = find_slot(day)"},
            ]},
        }]},
    }


def assert_clean(payload):
    blob = json.dumps(payload, ensure_ascii=False)
    for leak in LEAKS:
        assert leak not in blob, "leaked: %s" % leak


def test_the_scrubber_leaves_nothing_personal_and_keeps_the_trace():
    out = observability.before_send(leaky_event(), {})
    assert_clean(out)
    frame = out["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert frame["filename"] == "app.py" and frame["lineno"] == 120
    assert out["exception"]["values"][0]["type"] == "ValueError"
    assert out["exception"]["values"][0]["value"] == observability.WITHHELD
    assert out["request"]["url"] == "https://sakrclinic.pythonanywhere.com/book"
    assert out["tags"]["route"] == "/book"
    assert "user" not in out and "extra" not in out


def test_a_breadcrumb_keeps_where_it_happened_not_what_was_said():
    crumb = observability.before_breadcrumb(
        {"category": "log", "level": "info", "message": "my chest hurts",
         "data": {"phone": "01012345678"}}, {})
    assert crumb["category"] == "log"
    assert "data" not in crumb
    assert "my chest hurts" not in json.dumps(crumb, ensure_ascii=False)


def test_no_dsn_means_no_reporting(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert observability.init_app() is False


def test_the_client_is_configured_to_collect_no_personal_data(monkeypatch):
    sentry_sdk = pytest.importorskip("sentry_sdk")
    monkeypatch.setenv("SENTRY_DSN", "https://public@example.invalid/1")
    transport = CaptureTransport()
    assert observability.init_app(transport=transport) is True
    try:
        client = sentry_sdk.get_client()
        options = client.options
        assert options["data_collection"]["user_info"] is False
        assert options["data_collection"]["stack_frame_variables"] is False
        assert options["data_collection"]["http_bodies"] == []
        assert options["data_collection"]["cookies"]["mode"] == "off"
        assert options["data_collection"]["http_headers"]["request"]["mode"] == "off"
        assert options["data_collection"]["url_query_params"]["mode"] == "off"
        assert options["max_request_body_size"] == "never"
        assert options["before_send"] is observability.before_send
    finally:
        sentry_sdk.get_client().close()


def test_a_real_error_reaches_the_transport_without_the_patient(monkeypatch):
    sentry_sdk = pytest.importorskip("sentry_sdk")
    monkeypatch.setenv("SENTRY_DSN", "https://public@example.invalid/1")
    transport = CaptureTransport()
    assert observability.init_app(transport=transport) is True
    try:
        try:
            patient_name = "Ahmed Sakr"
            phone = "01012345678"
            raise ValueError("booking failed for %s %s" % (patient_name, phone))
        except ValueError:
            sentry_sdk.capture_exception()
        sentry_sdk.get_client().flush(timeout=5)
    finally:
        sentry_sdk.get_client().close()

    assert transport.envelopes, "nothing reached the transport"
    body = b"".join(e.serialize() for e in transport.envelopes).decode("utf-8", "replace")
    for leak in ("Ahmed Sakr", "01012345678"):
        assert leak not in body, "leaked: %s" % leak
    event = [json.loads(line) for line in body.splitlines() if line.startswith("{")][-1]
    assert event["exception"]["values"][0]["type"] == "ValueError"
    frames = event["exception"]["values"][0]["stacktrace"]["frames"]
    assert any(f.get("function") == "test_a_real_error_reaches_the_transport_without_the_patient"
               for f in frames), "the stack trace lost the frame that raised"
    assert all("vars" not in f for f in frames), "local variables were sent"
