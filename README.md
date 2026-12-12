# Auto Reels Bot

Licensed-content AI Reels platform for discovery, processing, Khmer translation,
approval, Facebook publishing, analytics, and monitoring.

## Safety rule

This project only publishes content with documented reuse rights and an approved
commercial license. YouTube public availability or a `#Shorts` tag does not
grant a publication license.

## Local setup

```bash
python -m venv .venv
.\\.venv\\Scripts\\activate
pip install -r requirements.txt
copy .env.example .env
python migrate.py
python app.py discover
gunicorn --bind 127.0.0.1:10000 webapp:app
```

For the worker:

```bash
python worker.py
```

## Commands

- `python app.py discover`
- `python app.py publish`
- `python app.py analytics`
- `python app.py watch`
- `python app.py auto`

## Tests

```bash
python -m unittest discover -s tests -v
```

## Publishing gate

Automatic publishing is disabled with `AUTO_PUBLISH_REELS=false`. Human review
must set a job to `APPROVED` through the dashboard/API, and the license is
validated again immediately before the Facebook publish operation.

Submit license evidence in the dashboard and approve the pending record only
after reviewing its rights holder, source, terms, and proof. External downloads
require an approved database record; candidate metadata alone is not accepted.
When enabled, the worker polls approved jobs regularly. If Facebook's response
is uncertain, the job is held in `PUBLISHING` for manual reconciliation to avoid
an automatic duplicate.
