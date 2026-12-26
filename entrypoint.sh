#!/bin/sh
# The database volume is mounted as root; the app runs as uid 10001.
set -e
mkdir -p /data
chown -R clinic:clinic /data 2>/dev/null || true
exec gosu clinic "$@"
