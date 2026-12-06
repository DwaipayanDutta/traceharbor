from __future__ import annotations

from fastapi import APIRouter, Request

from tracenest.api.dependencies import PrincipalDep
from tracenest.api.errors import ApiError
from tracenest.config import (
    CaptureSettings,
    ConfigError,
    RedactionSettings,
    normalize_log_level,
    save_settings,
)
from tracenest.schemas.api import SettingsPatch

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


@router.get("")
def get_settings(request: Request, principal: PrincipalDep) -> dict:
    if not principal.admin:
        raise ApiError(403, "forbidden", "Settings require local admin access")
    s = request.app.state.settings
    d = s.public_dict()
    d["data_dir"] = str(s.data_dir)
    d["database"] = "sqlite" if s.is_sqlite else "external"
    d["external_telemetry"] = False  # TraceHarbor never transmits telemetry
    return d


@router.patch("")
def patch_settings(body: SettingsPatch, request: Request, principal: PrincipalDep) -> dict:
    if not principal.admin:
        raise ApiError(403, "forbidden", "Settings require local admin access")
    s = request.app.state.settings
    data = body.model_dump(exclude_unset=True)
    if data.get("log_level") is None:
        data.pop("log_level", None)
    elif "log_level" in data:
        try:
            data["log_level"] = normalize_log_level(data["log_level"])
        except ValueError as exc:
            raise ApiError(422, "validation_error", str(exc)) from exc
    try:
        if "redaction" in data and data["redaction"] is not None:
            s.redaction = RedactionSettings(**{**s.redaction.model_dump(), **data.pop("redaction")})
        if "capture" in data and data["capture"] is not None:
            s.capture = CaptureSettings(**{**s.capture.model_dump(), **data.pop("capture")})
    except (ValueError, TypeError) as exc:
        raise ApiError(422, "validation_error", f"Invalid settings: {exc}") from exc
    for k, v in data.items():
        setattr(s, k, v)
    try:
        save_settings(s)
    except (OSError, ConfigError) as exc:
        raise ApiError(500, "settings_not_saved", f"Settings changed in memory but not saved: {exc}") from exc
    return get_settings(request, principal)
