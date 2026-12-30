from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pytest

from contracting_hub.config import sqlite_url_for_path
from tests.catalog_seed import write_seeded_database
from tests.smtp_server import MailServer, running_mail_server


@pytest.fixture(scope="session")
def browser_type_launch_args() -> dict[str, bool]:
    """Keep browser-backed E2E runs headless in automated loops."""
    return {"headless": True}


@pytest.fixture(scope="session")
def browser_context_args(
    browser_context_args: dict[str, object],
) -> dict[str, object]:
    """Apply a stable viewport for browser tests across local and CI runs."""
    return {
        **browser_context_args,
        "viewport": {"width": 1440, "height": 960},
    }


def _find_free_port() -> int:
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _tail_log(log_path: Path, *, max_chars: int = 12000) -> str:
    if not log_path.exists():
        return ""
    return log_path.read_text(encoding="utf-8")[-max_chars:]


def _wait_for_server(
    *,
    process: subprocess.Popen[str],
    url: str,
    log_path: Path,
    timeout_seconds: float = 30.0,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"The app exited before it became ready.\n\n{_tail_log(log_path)}")
        try:
            with urlopen(url, timeout=2) as response:
                if response.status < 500:
                    return
        except URLError, TimeoutError:
            time.sleep(0.2)
            continue

    raise RuntimeError(f"Timed out waiting for the app to start.\n\n{_tail_log(log_path)}")


def _stop_process_group(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return

    if hasattr(os, "killpg"):
        os.killpg(process.pid, signal.SIGTERM)
    else:
        process.terminate()

    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait(timeout=5)


@pytest.fixture(scope="session")
def mail_server() -> Iterator[MailServer]:
    """Receive every mail of the live app on this machine."""
    with running_mail_server() as server:
        yield server


@pytest.fixture(scope="session")
def live_server_url(
    project_root: Path, tmp_path_factory: pytest.TempPathFactory, mail_server: MailServer
) -> Iterator[str]:
    """Launch the real app against deterministic public catalog data."""
    working_dir = tmp_path_factory.mktemp("e2e_app")
    database_path = working_dir / "contracting_hub_e2e.db"
    instance_dir = working_dir / "instance"
    log_path = working_dir / "app.log"
    write_seeded_database(database_path)

    port = _find_free_port()
    app_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.update(
        {
            "PYTHONUNBUFFERED": "1",
            "CONTRACTING_HUB_ENV": "development",
            "CONTRACTING_HUB_DB_PATH": str(database_path),
            "CONTRACTING_HUB_INSTANCE_DIR": str(instance_dir),
            "CONTRACTING_HUB_PLAYGROUND_URL": "http://127.0.0.1:3210",
            "CONTRACTING_HUB_PUBLIC_URL": app_url,
            "SMTP_HOST": "127.0.0.1",
            "SMTP_PORT": str(mail_server.port),
            "SMTP_USERNAME": "",
            "SMTP_USE_TLS": "false",
            "CONTACT_EMAIL_FROM": "hub@example.test",
            "CONTRACTING_HUB_DB_URL": sqlite_url_for_path(database_path),
        }
    )

    log_handle = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "contracting_hub.app:app",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=project_root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )

    try:
        _wait_for_server(process=process, url=app_url, log_path=log_path)
        yield app_url
    finally:
        _stop_process_group(process)
        log_handle.close()
