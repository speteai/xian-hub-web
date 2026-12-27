"""Application settings and local environment helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from email.utils import parseaddr
from functools import lru_cache
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

from contracting_hub.utils.email_address import is_mailbox

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE_NAME = ".env"
DEFAULT_INSTANCE_DIR_NAME = ".local"
DEFAULT_SQLITE_FILENAME = "contracting_hub.db"
DEFAULT_ENVIRONMENT = "development"
ENVIRONMENTS = (DEFAULT_ENVIRONMENT, "production")
DEFAULT_PUBLIC_URL = "http://localhost:3000"
DEFAULT_SMTP_PORT = 587
DEFAULT_BOOTSTRAP_ADMIN_EMAIL = "admin@contractinghub.local"
DEFAULT_BOOTSTRAP_ADMIN_USERNAME = "admin"
DEFAULT_BOOTSTRAP_ADMIN_DISPLAY_NAME = "Local Admin"
DEFAULT_BOOTSTRAP_ADMIN_PASSWORD_HASH = "!bootstrap-admin-auth-pending!"


def _read_env_file(env_file: Path) -> dict[str, str]:
    """Parse a minimal dotenv file without adding a runtime dependency."""
    if not env_file.exists():
        return {}

    values: dict[str, str] = {}
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        key, separator, value = line.partition("=")
        if not separator:
            continue

        cleaned_key = key.strip()
        cleaned_value = value.strip().strip('"').strip("'")
        if cleaned_key:
            values[cleaned_key] = cleaned_value

    return values


def _resolve_path(value: str | None, *, base_dir: Path) -> Path | None:
    """Resolve a user-supplied filesystem path relative to the project root."""
    if value is None or not value.strip():
        return None

    path = Path(value).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (base_dir / path).resolve()


def _read_optional_text(value: str | None, *, default: str | None = None) -> str | None:
    """Normalize optional text settings while allowing blank values to disable them."""
    if value is None:
        return default

    cleaned_value = value.strip()
    if not cleaned_value:
        return None
    return cleaned_value


def sqlite_url_for_path(path: Path) -> str:
    """Convert a filesystem path into a SQLAlchemy SQLite URL."""
    resolved_path = path.expanduser().resolve()
    return f"sqlite:///{resolved_path.as_posix()}"


def _sqlite_path_from_url(database_url: str, *, base_dir: Path) -> Path | None:
    """Extract a filesystem path from a SQLite URL when possible."""
    sqlite_prefix = "sqlite:///"
    if not database_url.startswith(sqlite_prefix):
        return None

    raw_path = database_url.removeprefix(sqlite_prefix)
    if raw_path in {"", ":memory:"} or raw_path.startswith("file:"):
        return None

    return _resolve_path(raw_path, base_dir=base_dir)


def _normalize_database_url(database_url: str, *, base_dir: Path) -> str:
    """Normalize relative SQLite URLs so runtime and CLI calls agree on one path."""
    sqlite_path = _sqlite_path_from_url(database_url, base_dir=base_dir)
    if sqlite_path is None:
        return database_url
    return sqlite_url_for_path(sqlite_path)


def _database_settings(
    environment: Mapping[str, str], *, project_root: Path, instance_dir: Path
) -> tuple[str, Path | None]:
    database_url = environment.get("REFLEX_DB_URL") or environment.get("CONTRACTING_HUB_DB_URL")
    if database_url:
        normalized_url = _normalize_database_url(database_url, base_dir=project_root)
        return normalized_url, _sqlite_path_from_url(normalized_url, base_dir=project_root)

    sqlite_path = (
        _resolve_path(environment.get("CONTRACTING_HUB_DB_PATH"), base_dir=project_root)
        or (instance_dir / DEFAULT_SQLITE_FILENAME).resolve()
    )
    return sqlite_url_for_path(sqlite_path), sqlite_path


@dataclass(frozen=True)
class MailSettings:
    """The mail account of the hub. The main website reads the same variables."""

    host: str
    port: int
    username: str
    password: str = field(repr=False)
    use_tls: bool
    use_ssl: bool
    sender: str


def _read_port(value: str | None) -> int:
    text = (value or "").strip()
    port = int(text) if text.isascii() and text.isdigit() else 0
    return port if 0 < port < 65536 else DEFAULT_SMTP_PORT


def _read_flag(value: str | None, *, default: bool) -> bool:
    """Keep the default for an unknown word, so that a typo cannot turn encryption off."""
    word = (value or "").strip().lower()
    if word in {"1", "true", "yes", "on"}:
        return True
    return default and word not in {"0", "false", "no", "off"}


def _mail_settings(environment: Mapping[str, str]) -> MailSettings:
    username = environment.get("SMTP_USERNAME", "").strip()
    return MailSettings(
        host=environment.get("SMTP_HOST", "").strip(),
        port=_read_port(environment.get("SMTP_PORT")),
        username=username,
        password=environment.get("SMTP_PASSWORD", "").strip(),
        use_tls=_read_flag(environment.get("SMTP_USE_TLS"), default=True),
        use_ssl=_read_flag(environment.get("SMTP_USE_SSL"), default=False),
        sender=" ".join(environment.get("CONTACT_EMAIL_FROM", "").split()) or username,
    )


def _is_site_address(url: str) -> bool:
    """Return whether a link can start with this: scheme and host, nothing behind them."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        _ = parts.port  # urllib validates the port only when it is accessed.
    except ValueError:
        return False
    return (
        parts.scheme in {"http", "https"}
        and host is not None
        and url == f"{parts.scheme}://{parts.netloc}"
        and "@" not in url
        and not any(character.isspace() for character in url)
    )


@dataclass(frozen=True)
class AppSettings:
    """Resolved application settings for the local development environment."""

    environment: str
    env_file: Path
    project_root: Path
    instance_dir: Path
    database_url: str
    sqlite_database_path: Path | None
    bootstrap_admin_email: str | None
    bootstrap_admin_username: str | None
    bootstrap_admin_display_name: str | None
    bootstrap_admin_password_hash: str
    playground_url: str
    public_url: str
    mail: MailSettings
    alembic_config_path: Path
    migrations_dir: Path

    @property
    def uses_sqlite(self) -> bool:
        """Return whether the configured database is SQLite-backed."""
        return self.sqlite_database_path is not None or self.database_url.startswith("sqlite:")

    @property
    def prints_mail(self) -> bool:
        """Return whether mails go to the terminal, so that development needs no mail server."""
        return self.environment == DEFAULT_ENVIRONMENT and not self.mail.host

    @property
    def mail_problems(self) -> tuple[str, ...]:
        """Say what keeps the hub from sending mail. Empty when it can."""
        mail = self.mail
        server = (
            (bool(mail.host), "SMTP_HOST is not set"),
            (
                not mail.username or bool(mail.password),
                "SMTP_PASSWORD is needed with SMTP_USERNAME",
            ),
            (is_mailbox(parseaddr(mail.sender)[1]), "CONTACT_EMAIL_FROM needs an email address"),
        )
        site = (
            _is_site_address(self.public_url),
            "CONTRACTING_HUB_PUBLIC_URL needs the address of this site, like https://hub.example",
        )
        checks = (site,) if self.prints_mail else (*server, site)
        return tuple(problem for fine, problem in checks if not fine)

    def ensure_local_paths(self) -> None:
        """Create local filesystem directories required by the current settings."""
        if self.sqlite_database_path is not None:
            self.sqlite_database_path.parent.mkdir(parents=True, exist_ok=True)


def load_settings(
    *,
    project_root: Path = PROJECT_ROOT,
    environ: Mapping[str, str] | None = None,
    env_file: Path | None = None,
) -> AppSettings:
    """Load `.env` defaults and the supplied environment (process env when omitted)."""
    resolved_project_root = project_root.resolve()
    resolved_env_file = (env_file or (resolved_project_root / DEFAULT_ENV_FILE_NAME)).resolve()
    dotenv_values = _read_env_file(resolved_env_file)
    merged_environment = {**dotenv_values, **dict(os.environ if environ is None else environ)}

    environment_name = (
        _read_optional_text(merged_environment.get("CONTRACTING_HUB_ENV")) or DEFAULT_ENVIRONMENT
    )
    if environment_name not in ENVIRONMENTS:
        # Only "production" marks session cookies as Secure, so a typo must not pass.
        raise ValueError(f"CONTRACTING_HUB_ENV must be one of: {', '.join(ENVIRONMENTS)}")
    instance_dir = (
        _resolve_path(
            merged_environment.get("CONTRACTING_HUB_INSTANCE_DIR"),
            base_dir=resolved_project_root,
        )
        or (resolved_project_root / DEFAULT_INSTANCE_DIR_NAME).resolve()
    )
    bootstrap_admin_email = _read_optional_text(
        merged_environment.get("CONTRACTING_HUB_BOOTSTRAP_ADMIN_EMAIL"),
        default=DEFAULT_BOOTSTRAP_ADMIN_EMAIL,
    )
    bootstrap_admin_username = _read_optional_text(
        merged_environment.get("CONTRACTING_HUB_BOOTSTRAP_ADMIN_USERNAME"),
        default=DEFAULT_BOOTSTRAP_ADMIN_USERNAME,
    )
    bootstrap_admin_display_name = _read_optional_text(
        merged_environment.get("CONTRACTING_HUB_BOOTSTRAP_ADMIN_DISPLAY_NAME"),
        default=DEFAULT_BOOTSTRAP_ADMIN_DISPLAY_NAME,
    )
    bootstrap_admin_password_hash = (
        _read_optional_text(
            merged_environment.get("CONTRACTING_HUB_BOOTSTRAP_ADMIN_PASSWORD_HASH"),
            default=DEFAULT_BOOTSTRAP_ADMIN_PASSWORD_HASH,
        )
        or DEFAULT_BOOTSTRAP_ADMIN_PASSWORD_HASH
    )
    playground_url = (
        _read_optional_text(merged_environment.get("CONTRACTING_HUB_PLAYGROUND_URL"))
        or "http://127.0.0.1:3210"
    )
    public_url = (
        _read_optional_text(merged_environment.get("CONTRACTING_HUB_PUBLIC_URL"))
        or (DEFAULT_PUBLIC_URL if environment_name == DEFAULT_ENVIRONMENT else "")
    ).removesuffix("/")
    database_url, sqlite_database_path = _database_settings(
        merged_environment, project_root=resolved_project_root, instance_dir=instance_dir
    )

    return AppSettings(
        environment=environment_name,
        env_file=resolved_env_file,
        project_root=resolved_project_root,
        instance_dir=instance_dir,
        database_url=database_url,
        sqlite_database_path=sqlite_database_path,
        bootstrap_admin_email=bootstrap_admin_email,
        bootstrap_admin_username=bootstrap_admin_username,
        bootstrap_admin_display_name=bootstrap_admin_display_name,
        bootstrap_admin_password_hash=bootstrap_admin_password_hash,
        playground_url=playground_url,
        public_url=public_url,
        mail=_mail_settings(merged_environment),
        alembic_config_path=resolved_project_root / "alembic.ini",
        migrations_dir=resolved_project_root / "migrations",
    )


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return cached application settings for the current process."""
    return load_settings()


__all__ = [
    "AppSettings",
    "DEFAULT_ENVIRONMENT",
    "MailSettings",
    "PROJECT_ROOT",
    "get_settings",
    "load_settings",
    "sqlite_url_for_path",
]
