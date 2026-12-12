#!/bin/sh
python worker.py &
exec gunicorn --workers 1 --bind 0.0.0.0:10000 webapp:app
