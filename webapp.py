import os
import secrets
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, render_template_string, request, session
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf import CSRFProtect
from flask_wtf.csrf import generate_csrf

from database import AnalyticsRecord, JobEvent, LicenseRecord, PublishedVideo, VideoJob, WorkerHeartbeat, get_session, init_database
from pipeline_jobs import transition_job


APP_VERSION = "2.0.0"


def create_app() -> Flask:
    init_database()
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.getenv("DASHBOARD_SECRET_KEY") or secrets.token_hex(32)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SECURE"] = os.getenv("FORCE_HTTPS", "true").lower() == "true"
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    csrf = CSRFProtect(app)
    app.jinja_env.globals["csrf_token"] = generate_csrf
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

    @app.post("/api/jobs/<int:job_id>/approve")
    def approve_job(job_id):
        if not authenticated():
            return jsonify({"error": "Authentication required"}), 401
        reviewer = session.get("admin", "dashboard")
        with get_session() as db:
            job = db.query(VideoJob).filter_by(id=job_id).one_or_none()
            if job is None:
                return jsonify({"error": "Job not found"}), 404
            if job.status != "READY_FOR_REVIEW":
                return jsonify({"error": "Job must be READY_FOR_REVIEW"}), 409
            job.status = "APPROVED"
            job.approval_status = "APPROVED"
            job.approved_by = reviewer
            job.approved_at = datetime.now(timezone.utc)
            db.add(JobEvent(job_id=job.id, status="APPROVED", message=f"Approved by {reviewer}"))
            db.commit()
        return jsonify({"approved": True, "job_id": job_id})

    @app.post("/api/jobs/<int:job_id>/reject")
    def reject_job(job_id):
        if not authenticated():
            return jsonify({"error": "Authentication required"}), 401
        reviewer = session.get("admin", "dashboard")
        reason = str(request.json.get("reason") if request.is_json else request.form.get("reason") or "Rejected from dashboard")
        with get_session() as db:
            job = db.query(VideoJob).filter_by(id=job_id).one_or_none()
            if job is None:
                return jsonify({"error": "Job not found"}), 404
            job.status = "REJECTED"
            job.approval_status = "REJECTED"
            job.error = reason[:2000]
            db.add(JobEvent(job_id=job.id, status="REJECTED", message=f"Rejected by {reviewer}: {reason}"))
            db.commit()
        return jsonify({"rejected": True, "job_id": job_id})

    @app.post("/api/jobs/<int:job_id>/retry")
    def retry_job(job_id):
        if not authenticated():
            return jsonify({"error": "Authentication required"}), 401
        with get_session() as db:
            job = db.query(VideoJob).filter_by(id=job_id).one_or_none()
            if job is None:
                return jsonify({"error": "Job not found"}), 404
            job.status = "RETRY_PENDING"
            job.error = None
            job.lease_owner = None
            job.lease_until = None
            job.next_retry_at = datetime.now(timezone.utc)
            db.add(JobEvent(job_id=job.id, status="RETRY_PENDING", message="Retry requested from dashboard"))
            db.commit()
        return jsonify({"retry": True, "job_id": job_id})

    @app.post("/api/licenses/<int:license_id>/approve")
    def approve_license_api(license_id):
        if not authenticated():
            return jsonify({"error": "Authentication required"}), 401
        reviewer = session.get("admin", "dashboard")
        with get_session() as db:
            record = db.query(LicenseRecord).filter_by(id=license_id).one_or_none()
            if record is None:
                return jsonify({"error": "License not found"}), 404
            record.approved = True
            record.approval_status = "APPROVED"
            record.approved_at = datetime.now(timezone.utc)
            record.approver = reviewer
            db.commit()
        return jsonify({"approved": True, "license_id": license_id})

    @app.get("/", defaults={"path": ""})
    @app.get("/<path:path>")
    def dashboard(path):
        if not authenticated():
            return render_template_string(LOGIN_TEMPLATE)
        with get_session() as db:
            jobs = db.query(VideoJob).order_by(VideoJob.updated_at.desc()).limit(100).all()
            published = db.query(PublishedVideo).order_by(PublishedVideo.published_at.desc()).limit(20).all()
            licenses = db.query(LicenseRecord).order_by(LicenseRecord.id.desc()).limit(100).all()
        counts = {status: sum(job.status == status for job in jobs) for status in sorted(set(job.status for job in jobs))}
        return render_template_string(DASHBOARD_TEMPLATE, jobs=jobs, counts=counts, published=published, licenses=licenses)

    return app


LOGIN_TEMPLATE = """<!doctype html><html><head><title>Auto Reels Bot</title><style>body{font-family:system-ui;background:#0b1020;color:#e9edf6;max-width:420px;margin:15vh auto}input,button{box-sizing:border-box;width:100%;padding:.75rem;margin:.35rem 0}body{padding:1rem}</style></head><body><h1>Auto Reels Bot</h1><form id=\"login\"><input name=\"username\" placeholder=\"Username\" value=\"admin\"><input name=\"password\" type=\"password\" placeholder=\"Password\"><button>Sign in</button></form><script>document.querySelector('#login').onsubmit=async e=>{e.preventDefault();let f=new FormData(e.target);let r=await fetch('/login',{method:'POST',body:f});if(r.ok)location.reload();else alert('Invalid credentials')}</script></body></html>"""

DASHBOARD_TEMPLATE = """<!doctype html><html><head><meta name=\"csrf-token\" content=\"{{ csrf_token() }}\"><title>Auto Reels Bot</title><style>body{font-family:system-ui;background:#0b1020;color:#e9edf6;margin:0}.wrap{max-width:1100px;margin:auto;padding:1.5rem}.cards{display:flex;gap:.75rem;flex-wrap:wrap}.card{background:#151b31;padding:1rem;border-radius:.5rem;min-width:150px}table{width:100%;border-collapse:collapse}th,td{border-bottom:1px solid #30384f;padding:.65rem;text-align:left}.bad{color:#ff8383}.ok{color:#77d79a}a{color:#a8c7ff}button{padding:.35rem .6rem;margin:.1rem}</style></head><body><div class=\"wrap\"><h1>Auto Reels Bot</h1><h2>Pipeline overview</h2><div class=\"cards\">{% for status,count in counts.items() %}<div class=\"card\"><b>{{ status }}</b><br>{{ count }}</div>{% endfor %}</div><h2>Jobs</h2><table><tr><th>ID</th><th>Status</th><th>License</th><th>Approval</th><th>Updated</th><th>Actions</th></tr>{% for job in jobs %}<tr><td>{{ job.external_id }}</td><td>{{ job.status }}</td><td>{{ job.license_status }}</td><td>{{ job.approval_status }}</td><td>{{ job.updated_at }}</td><td>{% if job.status == 'READY_FOR_REVIEW' %}<button onclick=\"act('approve',{{job.id}})\">Approve</button><button onclick=\"act('reject',{{job.id}})\">Reject</button>{% elif job.status in ('FAILED','RETRY_PENDING') %}<button onclick=\"act('retry',{{job.id}})\">Retry</button>{% endif %}</td></tr>{% endfor %}</table><h2>License records</h2><table><tr><th>ID</th><th>Video</th><th>Status</th><th>Commercial</th><th>Modification</th><th>Action</th></tr>{% for license in licenses %}<tr><td>{{license.id}}</td><td>{{license.video_id}}</td><td>{{license.approval_status}}</td><td>{{license.commercial_use}}</td><td>{{license.modification_allowed}}</td><td>{% if license.approval_status != 'APPROVED' %}<button onclick=\"licenseAct({{license.id}})\">Approve</button>{% endif %}</td></tr>{% endfor %}</table><h2>Published</h2><table><tr><th>Video</th><th>Facebook ID</th><th>URL</th></tr>{% for item in published %}<tr><td>{{ item.video_id }}</td><td>{{ item.facebook_video_id or '-' }}</td><td>{% if item.facebook_url %}<a href=\"{{ item.facebook_url }}\">Open</a>{% else %}-{% endif %}</td></tr>{% endfor %}</table></div><script>const csrf=document.querySelector('meta[name=\"csrf-token\"]').content;async function act(action,id){await fetch(`/api/jobs/${id}/${action}`,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(action==='reject'?{reason:'Rejected from dashboard'}:{})});location.reload()}async function licenseAct(id){await fetch(`/api/licenses/${id}/approve`,{method:'POST',headers:{'X-CSRFToken':csrf}});location.reload()}</script></body></html>"""


app = create_app()
