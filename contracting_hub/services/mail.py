"""Send plain-text mails over SMTP without making a visitor or the server wait."""

from __future__ import annotations

import logging
import smtplib
import ssl
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from queue import Full, Queue
from threading import Lock, Thread

from contracting_hub.config import AppSettings, MailSettings, get_settings
from contracting_hub.utils.email_address import is_mailbox

SMTP_TIMEOUT_SECONDS = 10
MAIL_WORKERS = 4
MAX_WAITING_MAILS = 100

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Letter:
    """One mail to one person."""

    recipient: str
    subject: str
    body: str


def compose(letter: Letter, *, sender: str) -> EmailMessage:
    """Build the message. A line break in a header value raises instead of adding a header."""
    if not is_mailbox(letter.recipient):
        raise ValueError("The recipient is not one mailbox.")
    message = EmailMessage()
    message["From"] = sender
    message["To"] = letter.recipient
    message["Subject"] = letter.subject
    message["Date"] = formatdate()
    message["Message-ID"] = make_msgid(domain=parseaddr(sender)[1].partition("@")[2])
    message["Auto-Submitted"] = "auto-generated"  # keeps out-of-office replies away
    message.set_content(letter.body)
    return message


def _connect(mail: MailSettings) -> smtplib.SMTP:
    if mail.use_ssl:
        context = ssl.create_default_context()
        return smtplib.SMTP_SSL(mail.host, mail.port, timeout=SMTP_TIMEOUT_SECONDS, context=context)
    return smtplib.SMTP(mail.host, mail.port, timeout=SMTP_TIMEOUT_SECONDS)


def send_letter(letter: Letter, settings: AppSettings) -> None:
    """Hand one mail to the mail server, or print it in development."""
    message = compose(letter, sender=settings.mail.sender or "hub@localhost.localdomain")
    if settings.prints_mail:
        print(
            f"\n--- Mail to {letter.recipient}: {letter.subject}\n\n{letter.body}\n---", flush=True
        )
        return
    mail = settings.mail
    with _connect(mail) as client:
        if mail.use_tls and not mail.use_ssl:
            client.starttls(context=ssl.create_default_context())
        if mail.username:
            client.login(mail.username, mail.password)
        client.send_message(message, parseaddr(mail.sender)[1], [letter.recipient])


def _failure_reason(error: Exception) -> str:
    """Name a failure without its text, which can repeat addresses and passwords."""
    code = getattr(error, "smtp_code", None)
    return type(error).__name__ + (f" {code}" if code else "")


class Outbox:
    """A few threads that work through the waiting mails."""

    def __init__(self) -> None:
        self._waiting: Queue[tuple[Callable[[], None], Future[None]]] = Queue(MAX_WAITING_MAILS)
        self._started = False
        self._lock = Lock()

    def submit(self, job: Callable[[], None]) -> Future[None]:
        """Queue a job. The result carries its failure, which is in the log as well."""
        with self._lock:
            if not self._started:
                self._started = True
                for _ in range(MAIL_WORKERS):
                    # A daemon thread does not hold up the end of the server.
                    Thread(target=self._work, name="hub-mail", daemon=True).start()
        done: Future[None] = Future()
        try:
            self._waiting.put_nowait((job, done))
        except Full as error:
            logger.warning("A mail was dropped: %s are waiting already.", MAX_WAITING_MAILS)
            done.set_exception(error)
        return done

    def _work(self) -> None:
        while True:
            job, done = self._waiting.get()
            if not done.set_running_or_notify_cancel():
                continue
            try:
                job()
            except Exception as error:
                logger.warning("A mail could not be sent: %s", _failure_reason(error))
                done.set_exception(error)
            else:
                done.set_result(None)


OUTBOX = Outbox()


def report_mail_setup(settings: AppSettings | None = None) -> None:
    """Tell the operator at the start when the hub cannot send mail."""
    problems = (settings or get_settings()).mail_problems
    if problems:
        logger.warning(
            "The hub cannot send mail: %s. Until this is set, nobody can confirm an address or"
            " reset a password, and unconfirmed accounts cannot star or rate.",
            "; ".join(problems),
        )


__all__ = [
    "Letter",
    "OUTBOX",
    "Outbox",
    "compose",
    "report_mail_setup",
    "send_letter",
]
