import os, sys
# Demo mode is NOT set here: the live host turns it off in its WSGI config, and
import observability
observability.init_app()
# a local demo run opts in with CLINIC_DEMO_MODE=1. Nothing in this file turns it on.
sys.path.insert(0, "/home/sakrclinic/mysite")
import db
db.init()
from app import app  # the WSGI file imports `app` from this module
application = app
