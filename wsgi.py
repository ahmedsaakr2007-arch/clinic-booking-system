"""Production entry point for the container.

app.py refuses plain HTTP (it 301s to https) and Railway terminates TLS at its
proxy, so ProxyFix restores the real scheme and client address from the proxy
headers. Nothing else about the app changes.
"""
import db
from werkzeug.middleware.proxy_fix import ProxyFix

from app import app as _app

db.init()

app = ProxyFix(_app, x_for=1, x_proto=1, x_host=1)
