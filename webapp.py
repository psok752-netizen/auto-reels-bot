import os
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template_string, request, session
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf import CSRFProtect
from flask_wtf.csrf import generate_csrf

from database import AnalyticsRecord, JobEvent, LicenseEvent, LicenseRecord, PublishedVideo, VideoJob, WorkerHeartbeat, get_session, init_database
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

    def valid_http_url(value: object) -> bool:
        if not isinstance(value, str):
            return False
        parsed = urlparse(value.strip())
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)

    @app.post("/api/licenses")
    def submit_license_api():
        if not authenticated():
            return jsonify({"error": "Authentication required"}), 401
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "A JSON license record is required"}), 400
        required_text = (
            "video_id", "source_name", "source_url", "owner_rights_holder",
            "license_type", "license_url", "proof_url",
        )
        values = {key: payload.get(key) for key in required_text}
        missing = [key for key, value in values.items() if not isinstance(value, str) or not value.strip()]
        if missing:
            return jsonify({"error": f"Required fields missing: {', '.join(missing)}"}), 400
        if any(len(values[key]) > limit for key, limit in {
            "video_id": 255,
            "source_name": 255,
            "source_url": 2048,
            "owner_rights_holder": 255,
            "license_type": 255,
            "license_url": 2048,
            "proof_url": 2048,
        }.items()):
            return jsonify({"error": "One or more fields exceed the allowed length"}), 400
        for field in ("source_url", "license_url", "proof_url"):
            if not valid_http_url(values[field]):
                return jsonify({"error": f"{field} must be a valid HTTP(S) URL"}), 400
        if type(payload.get("commercial_use")) is not bool or type(payload.get("modification_allowed")) is not bool:
            return jsonify({"error": "Permission fields must be explicit true/false values"}), 400
        expires_at = None
        if payload.get("expires_at"):
            try:
                expires_at = datetime.fromisoformat(
                    str(payload["expires_at"]).replace("Z", "+00:00")
                )
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
            except ValueError:
                return jsonify({"error": "expires_at must be a valid ISO-8601 timestamp"}), 400

        with get_session() as db:
            existing = db.query(LicenseRecord).filter_by(video_id=values["video_id"].strip()).one_or_none()
            if existing is not None and existing.approval_status not in {"REJECTED", "REVOKED"}:
                return jsonify({"error": "A license record already exists for this video"}), 409
            record = existing or LicenseRecord(video_id=values["video_id"].strip())
            record.source_name = values["source_name"].strip()
            record.source_url = values["source_url"].strip()
            record.owner_rights_holder = values["owner_rights_holder"].strip()
            record.creator = values["owner_rights_holder"].strip()
            record.license_type = values["license_type"].strip()
            record.license_url = values["license_url"].strip()
            record.proof_url = values["proof_url"].strip()
            record.attribution_requirements = str(payload.get("attribution_requirements") or "").strip()
            record.commercial_use = payload["commercial_use"]
            record.modification_allowed = payload["modification_allowed"]
            record.expires_at = expires_at
            record.approved = False
            record.approval_status = "PENDING"
            record.revoked = False
            record.approver = None
            record.approved_at = None
            record.review_notes = None
            record.updated_at = datetime.now(timezone.utc)
            db.add(record)
            db.flush()
            db.add(LicenseEvent(
                license_id=record.id,
                status="PENDING",
                actor=session.get("admin", "dashboard"),
                message=(
                    "License resubmitted for manual review"
                    if existing is not None else "License submitted for manual review"
                ),
            ))
            db.commit()
            license_id = record.id
        return jsonify({"submitted": True, "license_id": license_id, "approval_status": "PENDING"}), 201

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
            if record.approval_status != "PENDING":
                return jsonify({"error": "Only pending license records can be approved"}), 409
            required_values = (
                record.video_id,
                record.source_name,
                record.source_url,
                record.owner_rights_holder,
                record.license_type,
                record.license_url,
                record.proof_url,
            )
            if not all(str(value or "").strip() for value in required_values):
                return jsonify({"error": "License record is incomplete"}), 409
            if not valid_http_url(record.source_url) or not valid_http_url(record.license_url) or not valid_http_url(record.proof_url):
                return jsonify({"error": "License evidence URLs must be valid HTTP(S) URLs"}), 409
            if not record.commercial_use or not record.modification_allowed:
                return jsonify({"error": "Commercial-use and modification permissions must be granted"}), 409
            expiry = record.expires_at
            if expiry and expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if record.revoked or (expiry and expiry <= datetime.now(timezone.utc)):
                return jsonify({"error": "Expired or revoked license cannot be approved"}), 409
            record.approved = True
            record.approval_status = "APPROVED"
            record.approved_at = datetime.now(timezone.utc)
            record.approver = reviewer
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                payload = {}
            record.review_notes = str(payload.get("notes") or "").strip() or None
            record.updated_at = datetime.now(timezone.utc)
            db.add(LicenseEvent(
                license_id=record.id,
                status="APPROVED",
                actor=reviewer,
                message=record.review_notes or "License approved",
            ))
            db.commit()
        return jsonify({"approved": True, "license_id": license_id})

    @app.post("/api/licenses/<int:license_id>/reject")
    def reject_license_api(license_id):
        if not authenticated():
            return jsonify({"error": "Authentication required"}), 401
        reviewer = session.get("admin", "dashboard")
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            payload = {}
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            return jsonify({"error": "A rejection reason is required"}), 400
        with get_session() as db:
            record = db.query(LicenseRecord).filter_by(id=license_id).one_or_none()
            if record is None:
                return jsonify({"error": "License not found"}), 404
            if record.approval_status != "PENDING":
                return jsonify({"error": "Only pending license records can be rejected"}), 409
            record.approved = False
            record.approval_status = "REJECTED"
            record.approved_at = datetime.now(timezone.utc)
            record.approver = reviewer
            record.review_notes = reason[:2000]
            record.updated_at = datetime.now(timezone.utc)
            db.add(LicenseEvent(
                license_id=record.id,
                status="REJECTED",
                actor=reviewer,
                message=record.review_notes,
            ))
            db.commit()
        return jsonify({"rejected": True, "license_id": license_id})

    @app.post("/api/licenses/<int:license_id>/revoke")
    def revoke_license_api(license_id):
        if not authenticated():
            return jsonify({"error": "Authentication required"}), 401
        reviewer = session.get("admin", "dashboard")
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            payload = {}
        reason = str(payload.get("reason") or "Revoked by reviewer").strip()
        with get_session() as db:
            record = db.query(LicenseRecord).filter_by(id=license_id).one_or_none()
            if record is None:
                return jsonify({"error": "License not found"}), 404
            if record.approval_status != "APPROVED" or not record.approved:
                return jsonify({"error": "Only approved licenses can be revoked"}), 409
            record.revoked = True
            record.approved = False
            record.approval_status = "REVOKED"
            record.approved_at = datetime.now(timezone.utc)
            record.approver = reviewer
            record.review_notes = reason[:2000]
            record.updated_at = datetime.now(timezone.utc)
            db.add(LicenseEvent(
                license_id=record.id,
                status="REVOKED",
                actor=reviewer,
                message=record.review_notes,
            ))
            db.commit()
        return jsonify({"revoked": True, "license_id": license_id})

    @app.get("/api/licenses/<int:license_id>/events")
    def license_events_api(license_id):
        if not authenticated():
            return jsonify({"error": "Authentication required"}), 401
        with get_session() as db:
            if db.query(LicenseRecord.id).filter_by(id=license_id).first() is None:
                return jsonify({"error": "License not found"}), 404
            events = db.query(LicenseEvent).filter_by(license_id=license_id).order_by(
                LicenseEvent.created_at.asc(),
                LicenseEvent.id.asc(),
            ).all()
            return jsonify({"events": [
                {
                    "status": event.status,
                    "actor": event.actor,
                    "message": event.message,
                    "created_at": event.created_at.isoformat(),
                }
                for event in events
            ]})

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

DASHBOARD_TEMPLATE = """<!doctype html>
<html><head><meta name="csrf-token" content="{{ csrf_token() }}"><title>Auto Reels Bot</title>
<style>
body{font-family:system-ui;background:#0b1020;color:#e9edf6;margin:0}.wrap{max-width:1100px;margin:auto;padding:1.5rem}
.cards{display:flex;gap:.75rem;flex-wrap:wrap}.card{background:#151b31;padding:1rem;border-radius:.5rem;min-width:150px}
table{width:100%;border-collapse:collapse}th,td{border-bottom:1px solid #30384f;padding:.65rem;text-align:left}
a{color:#a8c7ff}button,input,select{padding:.5rem;margin:.2rem}form{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:.3rem}
</style></head><body><div class="wrap"><h1>Auto Reels Bot</h1>
<h2>Pipeline overview</h2><div class="cards">{% for status,count in counts.items() %}<div class="card"><b>{{ status }}</b><br>{{ count }}</div>{% endfor %}</div>
<h2>Jobs</h2><table><tr><th>Video ID</th><th>Status</th><th>License</th><th>Approval</th><th>Updated</th><th>Actions</th></tr>
{% for job in jobs %}<tr><td>{{ job.external_id }}</td><td>{{ job.status }}</td><td>{{ job.license_status }}</td><td>{{ job.approval_status }}</td><td>{{ job.updated_at }}</td><td>
{% if job.status == 'READY_FOR_REVIEW' %}<button onclick="act('approve',{{job.id}})">Approve</button><button onclick="act('reject',{{job.id}})">Reject</button>{% elif job.status in ('FAILED','RETRY_PENDING') %}<button onclick="act('retry',{{job.id}})">Retry</button>{% endif %}
</td></tr>{% endfor %}</table>
<h2>Submit license for review</h2><form id="license-form">
<input name="video_id" placeholder="Video/job ID" required><input name="source_name" placeholder="Source name" required>
<input name="source_url" placeholder="Source URL" type="url" required><input name="owner_rights_holder" placeholder="Rights holder" required>
<input name="license_type" placeholder="License type" required><input name="license_url" placeholder="License terms URL" type="url" required>
<input name="proof_url" placeholder="Permission/evidence URL" type="url" required><input name="attribution_requirements" placeholder="Attribution requirements (if any)">
<input name="expires_at" type="datetime-local" aria-label="License expiration (optional)">
<select name="commercial_use" required><option value="">Commercial use?</option><option value="true">Allowed</option><option value="false">Not allowed</option></select>
<select name="modification_allowed" required><option value="">Modification?</option><option value="true">Allowed</option><option value="false">Not allowed</option></select>
<button type="submit">Submit for review</button></form>
<h2>License records</h2><table><tr><th>Video</th><th>Rights holder</th><th>Evidence</th><th>Status</th><th>Commercial</th><th>Modification</th><th>Review</th></tr>
{% for license in licenses %}<tr><td>{{license.video_id}}</td><td>{{license.owner_rights_holder}}</td><td><a href="{{license.source_url}}">Source</a> · <a href="{{license.license_url}}">Terms</a> · <a href="{{license.proof_url}}">Proof</a></td><td>{{license.approval_status}}</td><td>{{license.commercial_use}}</td><td>{{license.modification_allowed}}</td><td>{% if license.approval_status == 'PENDING' %}<button onclick="licenseAct({{license.id}})">Approve</button><button onclick="licenseReject({{license.id}})">Reject</button>{% elif license.approval_status == 'APPROVED' %}<button onclick="licenseRevoke({{license.id}})">Revoke</button>{% endif %}<button onclick="licenseHistory({{license.id}})">History</button></td></tr>{% endfor %}</table>
<h2>Published</h2><table><tr><th>Video</th><th>Facebook ID</th><th>URL</th></tr>{% for item in published %}<tr><td>{{ item.video_id }}</td><td>{{ item.facebook_video_id or '-' }}</td><td>{% if item.facebook_url %}<a href="{{ item.facebook_url }}">Open</a>{% else %}-{% endif %}</td></tr>{% endfor %}</table>
<p id="message" role="status"></p></div><script>
const csrf=document.querySelector('meta[name="csrf-token"]').content;
async function postJson(url,data){const response=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(data)});const result=await response.json();if(!response.ok)throw new Error(result.error||'Request failed');return result}
async function act(action,id){try{await postJson(`/api/jobs/${id}/${action}`,action==='reject'?{reason:'Rejected from dashboard'}:{});location.reload()}catch(error){showError(error)}}
async function licenseAct(id){try{await postJson(`/api/licenses/${id}/approve`,{});location.reload()}catch(error){showError(error)}}
async function licenseReject(id){const reason=prompt('Reason for rejection');if(!reason)return;try{await postJson(`/api/licenses/${id}/reject`,{reason});location.reload()}catch(error){showError(error)}}
async function licenseRevoke(id){const reason=prompt('Reason for revocation');if(!reason)return;try{await postJson(`/api/licenses/${id}/revoke`,{reason});location.reload()}catch(error){showError(error)}}
async function licenseHistory(id){try{const response=await fetch(`/api/licenses/${id}/events`);const result=await response.json();if(!response.ok)throw new Error(result.error||'Request failed');alert(result.events.map(event=>`${event.created_at} — ${event.status} — ${event.actor}: ${event.message||''}`).join('\n'))}catch(error){showError(error)}}
function showError(error){document.querySelector('#message').textContent=error.message}
document.querySelector('#license-form').addEventListener('submit',async event=>{event.preventDefault();const form=new FormData(event.currentTarget);const payload=Object.fromEntries(form.entries());payload.commercial_use=payload.commercial_use==='true';payload.modification_allowed=payload.modification_allowed==='true';if(!payload.expires_at)delete payload.expires_at;try{await postJson('/api/licenses',payload);location.reload()}catch(error){showError(error)}});
</script></body></html>"""


app = create_app()
