# Clinic booking system (Flask + SQLite) as a container image.
# The database and its encryption key live on a mounted volume (/data), never in the image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CLINIC_DB=/data/clinic.db \
    CLINIC_KEYFILE=/data/clinic.key \
    CLINIC_DEMO_DIR=/tmp/clinic-demo

WORKDIR /app

# gosu lets the entrypoint fix ownership of the mounted volume, then drop to the app user.
RUN apt-get update \
 && apt-get install -y --no-install-recommends gosu \
 && rm -rf /var/lib/apt/lists/*

# Dependencies first, so this layer is cached when only the code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn==23.0.0

# Then the application itself.
COPY . .

RUN useradd --create-home --uid 10001 clinic \
 && mkdir -p /data \
 && chown -R clinic:clinic /data /app \
 && chmod +x /app/entrypoint.sh

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
  CMD python -c "import os,urllib.request,sys; p=os.environ.get('PORT','8080'); sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+p+'/healthz', timeout=4).status==200 else 1)"

# entrypoint.sh (runs as root) gives the volume to uid 10001, then drops privileges.
ENTRYPOINT ["/app/entrypoint.sh"]
# One process, four threads: SQLite is one file and the app serialises its own writes.
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-8080} --workers 1 --threads 4 --timeout 60 --access-logfile - wsgi:app"]

# Temporary gate test: this layer must fail the build.
RUN echo "deliberate build failure to test the deploy gate" && exit 1
