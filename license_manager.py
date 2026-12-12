import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from database import LicenseRecord, get_session


class LicenseError(RuntimeError):
    pass


def verify_license(video: Mapping[str, Any]) -> dict[str, Any]:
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
    if license_data.get("approved") is not True:
        raise LicenseError("License approval is pending.")

    license_url = str(license_data["license_url"]).strip()
    proof_url = str(license_data["proof_url"]).strip()
    if not license_url.lower().startswith(("http://", "https://")):
        raise LicenseError("License URL must be a valid HTTP(S) URL.")
    if not proof_url.lower().startswith(("http://", "https://")):
        raise LicenseError("Proof URL must be a valid HTTP(S) URL.")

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
        session.commit()


def approve_license(video_id: str, license_data: Mapping[str, Any], reviewer: str) -> dict[str, Any]:
    approved = dict(license_data)
    approved["approved"] = True
    approved["verified_by"] = reviewer
    verified = verify_license({"license": approved})
    persist_license(video_id, verified)
    return verified
