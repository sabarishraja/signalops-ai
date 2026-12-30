"""Plain-text email over SMTP. Any provider works: Resend, Postmark, SES or a company mail server."""

import logging
import os
import re
import smtplib
import ssl
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.policy import SMTP

LOG = logging.getLogger("signalops.mail")


class Outcomes:
    """How sending goes since the server started, for the operator's alerts. No address and no text."""

    def __init__(self) -> None:
        self.failed_in_a_row = 0
        self.sent_any = False
        self._lock = threading.Lock()

    def note(self, sent: bool) -> None:
        with self._lock:
            self.failed_in_a_row = 0 if sent else self.failed_in_a_row + 1
            self.sent_any = self.sent_any or sent


@dataclass(frozen=True)
class Mailer:
    host: str
    port: int
    user: str
    sender: str
    password: str = field(repr=False, default="")
    console: bool = False  # Localhost only: print the message instead of sending it.
    outcomes: Outcomes = field(default_factory=Outcomes, repr=False, compare=False)

    @classmethod
    def from_env(cls, local: bool) -> "Mailer":
        host = os.getenv("SIGNALOPS_SMTP_HOST", "").strip()
        console = os.getenv("SIGNALOPS_EMAIL_CONSOLE", "").strip().casefold() in ("1", "true", "yes", "on")
        if not host and not (console and local):
            raise RuntimeError("SIGNALOPS_SMTP_HOST is required when SIGNALOPS_ACCOUNTS=1, so sign-in links can be "
                               "emailed. On localhost, SIGNALOPS_EMAIL_CONSOLE=1 prints them to the log instead.")
        sender = os.getenv("SIGNALOPS_SMTP_FROM", "").strip()
        if host and not sender:
            raise RuntimeError("SIGNALOPS_SMTP_FROM is required, for example: SignalOps <hello@yourdomain.com>.")
        return cls(host=host, port=int(os.getenv("SIGNALOPS_SMTP_PORT", "").strip() or 587),
                   user=os.getenv("SIGNALOPS_SMTP_USER", "").strip(), sender=sender,
                   password=os.getenv("SIGNALOPS_SMTP_PASSWORD", "").strip(), console=not host)

    @contextmanager
    def connect(self) -> Iterator[smtplib.SMTP]:
        """An encrypted, signed-in connection to the mail server."""
        context = ssl.create_default_context()
        if self.port == 465:
            connection: smtplib.SMTP = smtplib.SMTP_SSL(self.host, self.port, timeout=15, context=context)
        else:
            connection = smtplib.SMTP(self.host, self.port, timeout=15)
        with connection as server:
            if self.port != 465:
                server.starttls(context=context)
            if self.user:
                server.login(self.user, self.password)
            yield server

    def send(self, to: str, subject: str, body: str, unsubscribe: str = "") -> bool:
        """Send one message. A failure is logged without the address and never raised: the visitor must not learn
        from an error whether an address has an account. `unsubscribe` is a link that mail apps can offer as a button."""
        if self.console:
            LOG.warning("Email to %s: %s\n%s", to, subject, body)
            return True
        message = EmailMessage()
        if unsubscribe:  # The default policy would encode a long address, and mail apps would not recognise it.
            message = EmailMessage(SMTP.clone(max_line_length=998))
            message["List-Unsubscribe"] = f"<{unsubscribe}>"
            message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        message["From"], message["To"], message["Subject"] = self.sender, to, subject
        message.set_content(body)
        try:
            with self.connect() as server:
                server.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            LOG.error("An email could not be sent (%s).", type(exc).__name__)
            self.outcomes.note(False)
            return False
        self.outcomes.note(True)
        return True


def safe_name(name: str, instead: str = "a workspace") -> str:
    """A workspace or company name for an email. People choose these names, so one that looks like a link is left out."""
    name = " ".join(name.split())
    return instead if re.search(r"://|www\.|\w\.\w{2,}|/", name, re.IGNORECASE) else name
