import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from database import LicenseRecord, get_session


class LicenseError(RuntimeError):
    pass


def verify_license(
    video: Mapping[str, Any],
    *,
    require_database_record: bool = False,
) -> dict[str, Any]:
    video_id = str(video.get("video_id") or video.get("id") or "").strip()
    if video_id:
        with get_session() as session:
            record = session.query(LicenseRecord).filter_by(video_id=video_id).one_or_none()
            if record is not None:
                license_data = {
                    "source_name": record.source_name,
                    "creator": record.creator,
                    "owner_rights_holder": record.owner_rights_holder,
                    "source_url": record.source_url,
                    "license_type": record.license_type,
                    "license_url": record.license_url,
                    "commercial_use": record.commercial_use,
                    "modification_allowed": record.modification_allowed,
                    "attribution_requirements": record.attribution_requirements,
                    "proof_url": record.proof_url,
                    "approved": record.approved,
                    "approval_status": record.approval_status,
                    "expires_at": record.expires_at.isoformat() if record.expires_at else None,
                    "revoked": record.revoked,
                    "verified_by": record.verified_by,
                }
            else:
                license_data = None
    else:
        license_data = None

    if license_data is None and require_database_record:
        raise LicenseError("No database license record exists for this video.")
    if license_data is None:
        license_data = video.get("license")
    if not isinstance(license_data, Mapping):
        license_path = video.get("license_path")
        if license_path:
            path = Path(str(license_path)).resolve()
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                license_data = loaded if isinstance(loaded, dict) else None
            except (OSError, json.JSONDecodeError) as exc:
                raise LicenseError(f"Could not read license proof: {exc}") from exc

    if not isinstance(license_data, Mapping):
        raise LicenseError(
            "No verified license record. Add license metadata or obtain manual approval."
        )

    if require_database_record:
        required_database_fields = ("owner_rights_holder", "source_url")
        missing_database_fields = [
            field for field in required_database_fields
            if not str(license_data.get(field) or "").strip()
        ]
        if missing_database_fields:
            raise LicenseError(
                f"Database license record missing: {', '.join(missing_database_fields)}"
            )
        if license_data.get("approval_status") != "APPROVED":
            raise LicenseError("Database license approval is pending.")

    required = (
        "source_name",
        "creator",
        "license_type",
        "license_url",
        "commercial_use",
        "modification_allowed",
        "proof_url",
    )
    missing = [name for name in required if name not in license_data]
    if missing:
        raise LicenseError(f"License metadata missing: {', '.join(missing)}")
    if license_data.get("commercial_use") is not True:
        raise LicenseError("License does not explicitly permit commercial use.")
    if license_data.get("modification_allowed") is not True:
        raise LicenseError("License does not explicitly permit modification.")
    if license_data.get("approved") is not True:
        raise LicenseError("License approval is pending.")
    if license_data.get("revoked") is True:
        raise LicenseError("License has been revoked.")
    expires_at = license_data.get("expires_at")
    if expires_at:
        try:
            expiry = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry <= datetime.now(timezone.utc):
                raise LicenseError("License has expired.")
        except ValueError as exc:
            raise LicenseError("License expiration timestamp is invalid.") from exc

    license_url = str(license_data["license_url"]).strip()
    proof_url = str(license_data["proof_url"]).strip()
    urls = {"License URL": license_url, "Proof URL": proof_url}
    if require_database_record:
        urls["Source URL"] = str(license_data["source_url"]).strip()
    for label, url in urls.items():
        if not url.lower().startswith(("http://", "https://")):
            raise LicenseError(f"{label} must be a valid HTTP(S) URL.")

    return {
        **dict(license_data),
        "verification_date": datetime.now(timezone.utc).isoformat(),
    }


def persist_license(video_id: str, license_data: Mapping[str, Any]) -> None:
    with get_session() as session:
        record = session.query(LicenseRecord).filter_by(video_id=video_id).one_or_none()
        if record is None:
            record = LicenseRecord(video_id=video_id)
            session.add(record)
        record.source_name = str(license_data.get("source_name") or "")
        record.creator = str(license_data.get("creator") or "")
        record.owner_rights_holder = str(
            license_data.get("owner_rights_holder") or license_data.get("creator") or ""
        )
        record.source_url = str(
            license_data.get("source_url") or license_data.get("license_url") or ""
        )
        record.license_type = str(license_data.get("license_type") or "")
        record.license_url = str(license_data.get("license_url") or "")
        record.attribution_requirements = str(
            license_data.get("attribution_requirements") or ""
        )
        record.commercial_use = bool(license_data.get("commercial_use"))
        record.modification_allowed = bool(license_data.get("modification_allowed"))
        record.verified_by = str(license_data.get("verified_by") or "manual")
        record.proof_url = str(license_data.get("proof_url") or "")
        record.verification_date = str(license_data.get("verification_date") or "")
        record.approved = bool(license_data.get("approved"))
        record.approval_status = "APPROVED" if record.approved else "PENDING"
        record.revoked = bool(license_data.get("revoked"))
        record.approver = str(license_data.get("verified_by") or "")
        if record.approved:
            record.approved_at = datetime.now(timezone.utc)
        expires_at = license_data.get("expires_at")
        if expires_at:
            try:
                expiry = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
                record.expires_at = expiry
            except ValueError:
                record.expires_at = None
        session.commit()


def approve_license(video_id: str, license_data: Mapping[str, Any], reviewer: str) -> dict[str, Any]:
    approved = dict(license_data)
    approved["approved"] = True
    approved["verified_by"] = reviewer
    verified = verify_license({"license": approved})
    persist_license(video_id, verified)
    return verified
