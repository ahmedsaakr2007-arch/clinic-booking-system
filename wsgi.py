"""Production entry point for the container.

app.py refuses plain HTTP (it 301s to https) and Railway terminates TLS at its
proxy, so ProxyFix restores the real scheme and client address from the proxy
headers. Nothing else about the app changes.

Railway also probes /healthz from inside the container, over plain HTTP and
without proxy headers. The app would answer that probe with its https redirect,
and the deployment would never pass its healthcheck. The wrapper below marks
only that one internal request as https; every request that arrives from
outside still goes through the app's own redirect.
"""
import db
from werkzeug.middleware.proxy_fix import ProxyFix

from app import app as _app

db.init()


class _InternalHealthcheck:
    """Let the container's own /healthz probe through the https redirect."""

    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        if environ.get("PATH_INFO") == "/healthz" and not environ.get("HTTP_X_FORWARDED_PROTO"):
            environ["HTTP_X_FORWARDED_PROTO"] = "https"
        return self.application(environ, start_response)


app = _InternalHealthcheck(ProxyFix(_app, x_for=1, x_proto=1, x_host=1))
