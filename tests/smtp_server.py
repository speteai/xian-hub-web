"""A mail server on this machine that keeps what it receives."""

from __future__ import annotations

import re
import socketserver
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from email import message_from_bytes, policy
from email.message import EmailMessage


class MailServer(socketserver.ThreadingTCPServer):
    """Accepts every mail, unless `answers` replaces the reply to a command."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), _Conversation)
        self.answers: dict[str, bytes] = {}
        self.hanging = False
        self.mails: list[tuple[list[str], EmailMessage]] = []

    @property
    def port(self) -> int:
        return self.server_address[1]

    def last_to(self, address: str, *, subject: str = "") -> EmailMessage:
        """Return the latest mail to one address, once there is one with this subject."""

        def found() -> list[EmailMessage]:
            return [mail for to, mail in self.mails if address in to and subject in mail["Subject"]]

        wait_until(lambda: bool(found()))
        return found()[-1]

    def wait_for(self, count: int) -> list[tuple[list[str], EmailMessage]]:
        """Return all mails once there are `count` of them."""
        wait_until(lambda: len(self.mails) >= count)
        assert len(self.mails) == count
        return self.mails


class _Conversation(socketserver.StreamRequestHandler):
    server: MailServer

    def handle(self) -> None:
        if self.server.hanging:
            time.sleep(60)
            return
        recipients: list[str] = []
        self._answer("GREETING", b"220 test")
        while line := self.rfile.readline():
            command = line.split(b":")[0].split()[0].decode().upper()
            if command == "RCPT":
                recipients.append(re.search(rb"<(.*)>", line)[1].decode())
            if command == "DATA" and "DATA" not in self.server.answers:
                self.wfile.write(b"354 go\r\n")
                content = b""
                while (part := self.rfile.readline()) != b".\r\n":
                    content += part.removeprefix(b".")
                mail = message_from_bytes(content.replace(b"\r\n", b"\n"), policy=policy.default)
                self.server.mails.append((recipients, mail))
            self._answer(command, b"221 bye" if command == "QUIT" else b"250 ok")
            if command == "QUIT":
                return

    def _answer(self, command: str, usual: bytes) -> None:
        self.wfile.write(self.server.answers.get(command, usual) + b"\r\n")


@contextmanager
def running_mail_server(port: int = 0) -> Iterator[MailServer]:
    with MailServer(port) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()


def mailed_link(mail: EmailMessage) -> str:
    """The one link a mail offers to open."""
    [link] = re.findall(r"^https?://\S+#\S+$", mail.get_content(), re.MULTILINE)
    return link


def wait_until(condition: Callable[[], bool], *, timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
