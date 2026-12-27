"""Mails as a real mail server on this machine receives them."""

import random
import string
import threading
import time
from dataclasses import replace

import pytest

from contracting_hub.config import load_settings
from contracting_hub.services import mail
from contracting_hub.services.mail import Letter, Outbox, compose, report_mail_setup, send_letter
from contracting_hub.utils.email_address import is_mailbox
from tests.smtp_server import running_mail_server

LETTER = Letter("alice@example.test", "Hello", "Hello @alice,\n\n.a line with a dot\n")


@pytest.fixture
def server():
    with running_mail_server() as server:
        yield server


@pytest.fixture
def settings(server, tmp_path):
    return load_settings(
        project_root=tmp_path,
        environ={
            "SMTP_HOST": "127.0.0.1",
            "SMTP_PORT": str(server.port),
            "SMTP_USE_TLS": "false",
            "CONTACT_EMAIL_FROM": "Xian Hub <hub@example.test>",
        },
    )


def test_the_server_receives_one_plain_mail(server, settings) -> None:
    send_letter(LETTER, settings)

    [(recipients, received)] = server.mails
    assert recipients == ["alice@example.test"]
    assert (received["From"], received["To"]) == (
        "Xian Hub <hub@example.test>",
        "alice@example.test",
    )
    assert received["Subject"] == "Hello"
    assert received["Date"]
    assert received["Message-ID"].endswith("@example.test>")
    assert received["Auto-Submitted"] == "auto-generated"
    assert received.get_content_type() == "text/plain"
    assert received.get_content() == LETTER.body


def test_a_password_is_never_sent_when_the_server_offers_no_encryption(server, settings) -> None:
    server.answers["AUTH"] = b"235 ok"
    account = replace(settings.mail, use_tls=True, username="hub", password="secret")

    with pytest.raises(mail.smtplib.SMTPNotSupportedError):
        send_letter(LETTER, replace(settings, mail=account))

    assert server.mails == []


@pytest.mark.parametrize("subject", ["Hello\r\nBcc: eve@example.test", "Hello\nX: y"])
def test_a_line_break_in_a_header_is_refused(subject) -> None:
    with pytest.raises(ValueError):
        compose(replace(LETTER, subject=subject), sender="hub@example.test")


@pytest.mark.parametrize(
    "address",
    [
        "a<eve@example.test>",
        "(a)eve@example.test",
        "eve@example.test,bob@example.test",
        "eve,bob@example.test",
        "eve@example.test\r\nBcc:bob@example.test",
        "eve@example.test\n",
        '"eve"@example.test',
        "eve@[127.0.0.1]",
        "eve@example",
        "eve@-example.test",
        "\u00e9ve@example.test",
        "\u212aeve@example.test",
        "e" * 250 + "@example.test",
        "",
    ],
)
def test_only_a_plain_mailbox_gets_mail(address) -> None:
    assert not is_mailbox(address)
    with pytest.raises(ValueError):
        compose(replace(LETTER, recipient=address), sender="hub@example.test")


def test_the_longest_address_has_254_characters() -> None:
    assert is_mailbox("e" * 241 + "@example.test")
    assert not is_mailbox("e" * 242 + "@example.test")


def test_every_accepted_address_reaches_the_server_unchanged(server, settings) -> None:
    rng = random.Random(19)
    addresses = {"A.Lice+tag@Mail.Example.test", "a..b@example.test", "%a!b@example.test"}
    while len(addresses) < 60:
        name = "".join(rng.choices(string.printable.strip(), k=rng.randint(1, 6)))
        if is_mailbox(f"{name}@example.test"):
            addresses.add(f"{name}@example.test")

    for address in sorted(addresses):
        send_letter(replace(LETTER, recipient=address), settings)

    assert [recipients for recipients, _ in server.mails] == [[a] for a in sorted(addresses)]
    assert [received["To"] for _, received in server.mails] == sorted(addresses)


def test_development_prints_the_mail(tmp_path, capsys) -> None:
    send_letter(LETTER, load_settings(project_root=tmp_path, environ={}))

    printed = capsys.readouterr().out
    assert "alice@example.test" in printed
    assert LETTER.body in printed


@pytest.mark.parametrize(
    ("command", "answer", "reason"),
    [
        ("RCPT", b"550 no alice@example.test here", "SMTPRecipientsRefused"),
        ("AUTH", b"535 wrong password secret", "SMTPAuthenticationError 535"),
        ("DATA", b"554 alice@example.test is spam", "SMTPDataError 554"),
    ],
)
def test_a_refusal_is_logged_without_address_or_password(
    server, settings, caplog, command, answer, reason
) -> None:
    server.answers = {"EHLO": b"250-test\r\n250 AUTH PLAIN", "AUTH": b"235 ok", command: answer}
    account = replace(settings, mail=replace(settings.mail, username="hub", password="secret"))

    sent = Outbox().submit(lambda: send_letter(LETTER, account))

    assert sent.exception(timeout=5) is not None
    assert caplog.messages == [f"A mail could not be sent: {reason}"]
    assert "alice" not in caplog.text
    assert "secret" not in caplog.text


def test_a_hanging_mail_server_holds_up_nobody(server, settings, caplog, monkeypatch) -> None:
    monkeypatch.setattr(mail, "SMTP_TIMEOUT_SECONDS", 0.3)
    server.hanging = True
    started = time.monotonic()

    sent = Outbox().submit(lambda: send_letter(LETTER, settings))

    assert time.monotonic() - started < 0.2
    assert sent.exception(timeout=5) is not None
    assert caplog.messages == ["A mail could not be sent: SMTPServerDisconnected"]


def test_a_full_outbox_refuses_and_recovers(monkeypatch, caplog) -> None:
    monkeypatch.setattr(mail, "MAIL_WORKERS", 1)
    monkeypatch.setattr(mail, "MAX_WAITING_MAILS", 2)
    outbox, release, running, sent = Outbox(), threading.Event(), threading.Event(), []

    def slow() -> None:
        running.set()
        release.wait(5)

    outbox.submit(slow)
    assert running.wait(5)
    waiting = [outbox.submit(lambda name=name: sent.append(name)) for name in "ab"]
    refused = outbox.submit(lambda: sent.append("c"))

    assert refused.done() and refused.exception() is not None
    assert caplog.messages == ["A mail was dropped: 2 are waiting already."]
    assert waiting[0].cancel()
    release.set()
    waiting[1].result(timeout=5)
    outbox.submit(lambda: sent.append("d")).result(timeout=5)
    assert sent == ["b", "d"]


def test_mails_are_sent_side_by_side() -> None:
    outbox, together = Outbox(), threading.Barrier(mail.MAIL_WORKERS)

    for sent in [outbox.submit(lambda: together.wait(5)) for _ in range(mail.MAIL_WORKERS)]:
        sent.result(timeout=5)


def test_the_start_names_what_is_missing(tmp_path, caplog) -> None:
    report_mail_setup(load_settings(project_root=tmp_path, environ={}))
    assert caplog.messages == []

    report_mail_setup(
        load_settings(project_root=tmp_path, environ={"CONTRACTING_HUB_ENV": "production"})
    )
    [message] = caplog.messages
    assert "SMTP_HOST" in message and "CONTRACTING_HUB_PUBLIC_URL" in message
