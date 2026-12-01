#!/bin/sh
# Lanceur pour cron : charge config.env puis exécute la veille.
set -eu
cd "$(dirname "$0")"
set -a; . ./config.env; set +a
exec python3 breach_watch.py "$@" >> breach_watch.log 2>&1
