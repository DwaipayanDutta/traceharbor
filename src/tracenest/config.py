"""Server/CLI configuration.

Precedence (highest first): explicit overrides (CLI flags) > environment
(``TRACENEST_*``) > ``config.json`` in the data directory > defaults.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

DEFAULT_HOST = "127.0.0.1"
LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


def normalize_log_level(value: str) -> str:
    level = value.strip().upper()
    level = "WARNING" if level == "WARN" else level
    if level not in LOG_LEVELS:
        raise ValueError(f"log_level must be one of {', '.join(sorted(LOG_LEVELS))} (got {value!r})")
    return level
DEFAULT_PORT = 7331
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

DEFAULT_SENSITIVE_KEYS = [
    "password", "passwd", "secret", "token", "api_key", "apikey", "authorization",
    "auth", "cookie", "set-cookie", "private_key", "access_key", "credentials",
]  # fmt: skip


class RedactionSettings(BaseModel):
    enabled: bool = True
    keys: list[str] = Field(default_factory=lambda: list(DEFAULT_SENSITIVE_KEYS))
    patterns: list[str] = Field(default_factory=list)  # extra value regexes
    detect_secrets: bool = True  # built-in secret value detectors (sk-..., AKIA..., JWT, ...)


class CaptureSettings(BaseModel):
    inputs: bool = True
    outputs: bool = True


class Settings(BaseModel):
    host: str = DEFAULT_HOST
    port: int = Field(DEFAULT_PORT, ge=1, le=65535)
    data_dir: Path = Field(default_factory=lambda: default_data_dir())
    database_url: str | None = None  # default: sqlite in data_dir
    log_level: str = "INFO"
    log_format: str = "console"  # console | json
    open_browser: bool = True
    allow_remote: bool = False  # explicit opt-in for non-localhost binding
    require_auth: bool | None = None  # None => auto (True when bound beyond localhost)
    allowed_hosts: list[str] = Field(default_factory=list)

    @field_validator("log_level")
    @classmethod
    def _valid_log_level(cls, v: str) -> str:
        return normalize_log_level(v)
    default_project: str = "default"
    retention_days: int | None = Field(None, ge=1)
    max_request_bytes: int = 10 * 1024 * 1024
    max_payload_bytes: int = 2 * 1024 * 1024
    rate_limit_per_minute: int = 1200  # applied only when authentication is required
    redaction: RedactionSettings = Field(default_factory=RedactionSettings)
    capture: CaptureSettings = Field(default_factory=CaptureSettings)

    @property
    def is_local_bind(self) -> bool:
        return self.host in LOCAL_HOSTS

    @property
    def auth_required(self) -> bool:
        if self.require_auth is not None:
            return self.require_auth
        return not self.is_local_bind

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'tracenest.db').as_posix()}"

    @property
    def is_sqlite(self) -> bool:
        return self.db_url.startswith("sqlite")

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def pid_file(self) -> Path:
        return self.data_dir / "tracenest.pid"

    @property
    def config_file(self) -> Path:
        return self.data_dir / "config.json"

    @property
    def url(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::") else self.host  # noqa: S104
        return f"http://{host}:{self.port}"

    def public_dict(self) -> dict[str, Any]:
        """Settings safe to show in UI/CLI (database passwords are masked)."""
        d = json.loads(self.model_dump_json())
        if self.database_url and "@" in self.database_url:
            scheme, rest = self.database_url.split("://", 1)
            d["database_url"] = f"{scheme}://***@{rest.rsplit('@', 1)[1]}"
        d["auth_required"] = self.auth_required
        return d


def default_data_dir() -> Path:
    env = os.environ.get("TRACENEST_DATA_DIR") or os.environ.get("TRACENEST_HOME")
    return Path(env).expanduser() if env else Path.home() / ".tracenest"


_ENV_MAP: dict[str, tuple[str, type]] = {
    "TRACENEST_HOST": ("host", str),
    "TRACENEST_PORT": ("port", int),
    "TRACENEST_DATABASE_URL": ("database_url", str),
    "TRACENEST_LOG_LEVEL": ("log_level", str),
    "TRACENEST_LOG_FORMAT": ("log_format", str),
    "TRACENEST_ALLOW_REMOTE": ("allow_remote", bool),
    "TRACENEST_REQUIRE_AUTH": ("require_auth", bool),
    "TRACENEST_RETENTION_DAYS": ("retention_days", int),
    "TRACENEST_ALLOWED_HOSTS": ("allowed_hosts", list),
}


def _coerce_bool(v: str) -> bool:
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _coerce_env(env: str, raw: str, typ: type) -> Any:
    """Convert an environment value; invalid input is a ConfigError naming the variable."""
    try:
        if typ is bool:
            return _coerce_bool(raw)
        if typ is list:
            return [item.strip() for item in raw.split(",") if item.strip()]
        return typ(raw)
    except ValueError as exc:
        raise ConfigError(f"Invalid value for environment variable {env}: {raw!r} ({exc})") from exc


def load_settings(data_dir: Path | str | None = None, **overrides: Any) -> Settings:
    """Load settings; ``overrides`` with value ``None`` are ignored."""
    base_dir = Path(data_dir).expanduser() if data_dir else default_data_dir()
    values: dict[str, Any] = {}
    cfg = base_dir / "config.json"
    if cfg.exists():
        try:
            values.update(json.loads(cfg.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"Cannot read {cfg}: {exc}. Fix or delete the file.") from exc
    for env, (key, typ) in _ENV_MAP.items():
        if env in os.environ:
            values[key] = _coerce_env(env, os.environ[env], typ)
    values.update({k: v for k, v in overrides.items() if v is not None})
    values["data_dir"] = base_dir
    try:
        return Settings(**values)
    except ValidationError as exc:
        raise ConfigError(f"Invalid configuration: {exc}") from exc


def save_settings(settings: Settings) -> None:
    """Persist settings (excluding data_dir) atomically to config.json."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    payload = json.loads(settings.model_dump_json(exclude={"data_dir"}))
    fd, tmp = tempfile.mkstemp(dir=settings.data_dir, prefix=".config-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        os.replace(tmp, settings.config_file)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def set_dotted(settings: Settings, key: str, raw: str) -> Settings:
    """Return new settings with ``key`` (dotted path) set from a string value."""
    data = json.loads(settings.model_dump_json())
    parts = key.split(".")
    node = data
    for p in parts[:-1]:
        if not isinstance(node, dict) or p not in node:
            raise ConfigError(f"Unknown setting: {key}")
        node = node[p]
    if not isinstance(node, dict) or parts[-1] not in node:
        raise ConfigError(f"Unknown setting: {key}")
    try:
        value: Any = json.loads(raw)
    except json.JSONDecodeError:
        value = raw
    node[parts[-1]] = value
    data["data_dir"] = settings.data_dir
    try:
        return Settings(**data)
    except ValidationError as exc:
        raise ConfigError(f"Invalid value for {key}: {exc.errors()[0]['msg']}") from exc


class ConfigError(Exception):
    """Raised for unreadable or invalid configuration."""
