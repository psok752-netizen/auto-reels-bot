import os
import secrets
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, render_template_string, request, session
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf import CSRFProtect

from database import AnalyticsRecord, JobEvent, PublishedVideo, VideoJob, WorkerHeartbeat, get_session, init_database


APP_VERSION = "2.0.0"


def create_app() -> Flask:
    init_database()
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.getenv("DASHBOARD_SECRET_KEY") or secrets.token_hex(32)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SECURE"] = os.getenv("FORCE_HTTPS", "true").lower() == "true"
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    csrf = CSRFProtect(app)
    Limiter(
        get_remote_address,
        app=app,
        default_limits=[os.getenv("DASHBOARD_RATE_LIMIT", "120 per minute")],
    )

    @app.get("/health")
    def health():
        database_ok = True
        queue_status = "unknown"
        try:
            with get_session() as db:
                db.execute(__import__("sqlalchemy").text("SELECT 1"))
                queued = db.query(VideoJob).filter(
                    VideoJob.status.in_(("QUEUED", "DISCOVERED", "LICENSE_APPROVED"))
                ).count()
                queue_status = f"{queued} queued"
        except Exception:
            database_ok = False
        heartbeat_status = "unknown"
        try:
            with get_session() as db:
                recent = datetime.now(timezone.utc) - timedelta(minutes=5)
                worker = db.query(WorkerHeartbeat).filter(WorkerHeartbeat.last_seen >= recent).first()
                heartbeat_status = "healthy" if worker else "not_reporting"
        except Exception:
            heartbeat_status = "unknown"
        status = "ok" if database_ok else "degraded"
        return jsonify({
            "status": status,
            "application": "AUTO REELS BOT",
            "version": APP_VERSION,
            "database": "connected" if database_ok else "unavailable",
            "worker": heartbeat_status,
            "queue": queue_status,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }), 200 if database_ok else 503

    @app.get("/ready")
    def ready():
        try:
            with get_session() as db:
                db.execute(__import__("sqlalchemy").text("SELECT 1"))
        except Exception:
            return jsonify({"ready": False, "reason": "database unavailable"}), 503
        return jsonify({"ready": True, "timestamp": datetime.now(timezone.utc).isoformat()})

    def authenticated() -> bool:
        username = os.getenv("DASHBOARD_USERNAME", "admin")
        password = os.getenv("DASHBOARD_PASSWORD")
        return bool(password and session.get("admin") == username)

    @app.post("/login")
    def login():
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if (
            username == os.getenv("DASHBOARD_USERNAME", "admin")
            and password
            and secrets.compare_digest(password, os.getenv("DASHBOARD_PASSWORD", ""))
        ):
            session.clear()
            session["admin"] = username
            return jsonify({"authenticated": True})
        return jsonify({"authenticated": False, "error": "Invalid credentials"}), 401
    csrf.exempt(login)

    @app.post("/logout")
    def logout():
        session.clear()
        return jsonify({"authenticated": False})

    @app.get("/", defaults={"path": ""})
    @app.get("/<path:path>")
    def dashboard(path):
        if not authenticated():
            return render_template_string(LOGIN_TEMPLATE)
        with get_session() as db:
            jobs = db.query(VideoJob).order_by(VideoJob.updated_at.desc()).limit(100).all()
            published = db.query(PublishedVideo).order_by(PublishedVideo.published_at.desc()).limit(20).all()
        counts = {status: sum(job.status == status for job in jobs) for status in sorted(set(job.status for job in jobs))}
        return render_template_string(DASHBOARD_TEMPLATE, jobs=jobs, counts=counts, published=published)

    return app


LOGIN_TEMPLATE = """<!doctype html><html><head><title>Auto Reels Bot</title><style>body{font-family:system-ui;background:#0b1020;color:#e9edf6;max-width:420px;margin:15vh auto}input,button{box-sizing:border-box;width:100%;padding:.75rem;margin:.35rem 0}body{padding:1rem}</style></head><body><h1>Auto Reels Bot</h1><form id=\"login\"><input name=\"username\" placeholder=\"Username\" value=\"admin\"><input name=\"password\" type=\"password\" placeholder=\"Password\"><button>Sign in</button></form><script>document.querySelector('#login').onsubmit=async e=>{e.preventDefault();let f=new FormData(e.target);let r=await fetch('/login',{method:'POST',body:f});if(r.ok)location.reload();else alert('Invalid credentials')}</script></body></html>"""

DASHBOARD_TEMPLATE = """<!doctype html><html><head><title>Auto Reels Bot</title><style>body{font-family:system-ui;background:#0b1020;color:#e9edf6;margin:0}.wrap{max-width:1100px;margin:auto;padding:1.5rem}.cards{display:flex;gap:.75rem;flex-wrap:wrap}.card{background:#151b31;padding:1rem;border-radius:.5rem;min-width:150px}table{width:100%;border-collapse:collapse}th,td{border-bottom:1px solid #30384f;padding:.65rem;text-align:left}.bad{color:#ff8383}.ok{color:#77d79a}a{color:#a8c7ff}</style></head><body><div class=\"wrap\"><h1>Auto Reels Bot</h1><h2>Pipeline overview</h2><div class=\"cards\">{% for status,count in counts.items() %}<div class=\"card\"><b>{{ status }}</b><br>{{ count }}</div>{% endfor %}</div><h2>Jobs</h2><table><tr><th>ID</th><th>Status</th><th>License</th><th>QC</th><th>Updated</th></tr>{% for job in jobs %}<tr><td>{{ job.external_id }}</td><td>{{ job.status }}</td><td>{{ job.license_status }}</td><td>{{ job.qc_status }}</td><td>{{ job.updated_at }}</td></tr>{% endfor %}</table><h2>Published</h2><table><tr><th>Video</th><th>Facebook ID</th><th>URL</th></tr>{% for item in published %}<tr><td>{{ item.video_id }}</td><td>{{ item.facebook_video_id or '-' }}</td><td>{% if item.facebook_url %}<a href=\"{{ item.facebook_url }}\">Open</a>{% else %}-{% endif %}</td></tr>{% endfor %}</table></div></body></html>"""


app = create_app()
