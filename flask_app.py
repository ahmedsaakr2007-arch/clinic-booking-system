import os, sys
os.environ.setdefault("CLINIC_DEMO_MODE", "1")
sys.path.insert(0, "/home/sakrclinic/mysite")
import db
db.init()
from app import app  # the WSGI file imports `app` from this module
application = app
