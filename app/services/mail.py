"""Send reminder messages through SMTP or Brevo's HTTPS API."""
import json
import smtplib
import ssl
import time
from contextlib import suppress
from dataclasses import dataclass, field
from email.message import EmailMessage
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"
BREVO_EVENTS_URL = "https://api.brevo.com/v3/smtp/statistics/events"

# Brevo events meaning the email will never arrive. Soft bounces and deferrals
# are retried by Brevo itself, so they are not counted as failures.
BREVO_REJECTION_EVENTS = {"error", "blocked", "invalid", "hardbounce"}
# Events meaning the email reached the recipient's mail server.
BREVO_SETTLED_EVENTS = {"delivered", "opened", "clicks", "click", "loadedbyproxy", "spam", "unsubscribed"}


class MailRejected(Exception):
    """The mail provider did not accept the message."""


class MailUnconfirmed(Exception):
    """The mail provider did not confirm the handoff."""


def _validate_sender(sender):
    header = EmailMessage()
    header["From"] = sender
    addresses = header["From"].addresses
    if len(addresses) != 1 or header["From"].defects or not addresses[0].domain:
        raise ValueError("Set MAIL_DEFAULT_SENDER to one valid email address.")


@dataclass(frozen=True)
class MailSettings:
    server: str
    port: int
    security: str
    sender: str
    username: str | None = None
    password: str | None = field(default=None, repr=False)

    @classmethod
    def from_config(cls, config):
        server = (config.get("MAIL_SERVER") or "").strip()
        sender = (config.get("MAIL_DEFAULT_SENDER") or "").strip()
        if not server or not sender:
            raise ValueError("Set MAIL_SERVER and MAIL_DEFAULT_SENDER before running reminders.")
        _validate_sender(sender)

        security = config["MAIL_SECURITY"].strip().lower()
        default_ports = {"starttls": 587, "ssl": 465, "none": 25}
        if security not in default_ports:
            raise ValueError("MAIL_SECURITY must be starttls, ssl, or none.")
        try:
            port = int(config.get("MAIL_PORT") or default_ports[security])
        except ValueError:
            raise ValueError("MAIL_PORT must be an integer from 1 to 65535.") from None
        if not 1 <= port <= 65535:
            raise ValueError("MAIL_PORT must be an integer from 1 to 65535.")

        username = config.get("MAIL_USERNAME")
        password = config.get("MAIL_PASSWORD")
        if bool(username) != bool(password):
            raise ValueError("Set both MAIL_USERNAME and MAIL_PASSWORD for authenticated SMTP.")
        if username and security == "none":
            raise ValueError("Use starttls or ssl with SMTP credentials.")
        return cls(server, port, security, sender, username, password)


@dataclass(frozen=True)
class BrevoSettings:
    sender: str
    api_key: str = field(repr=False)


def mail_settings_from_config(config):
    transport = config.get("MAIL_TRANSPORT", "smtp").strip().lower()
    if transport == "smtp":
        return MailSettings.from_config(config)
    if transport != "brevo":
        raise ValueError("MAIL_TRANSPORT must be smtp or brevo.")

    sender = (config.get("MAIL_DEFAULT_SENDER") or "").strip()
    api_key = (config.get("BREVO_API_KEY") or "").strip()
    if not sender or not api_key:
        raise ValueError("Set BREVO_API_KEY and MAIL_DEFAULT_SENDER before running reminders with Brevo.")
    _validate_sender(sender)
    return BrevoSettings(sender, api_key)


def deliver(settings, message):
    """Hand the message over. Returns Brevo's message ID when there is one."""
    if isinstance(settings, BrevoSettings):
        return _deliver_via_brevo(settings, message)

    connection = None
    handing_off = False
    try:
        if settings.security == "ssl":
            connection = smtplib.SMTP_SSL(settings.server, settings.port, timeout=10, context=ssl.create_default_context())
        else:
            connection = smtplib.SMTP(settings.server, settings.port, timeout=10)
            if settings.security == "starttls":
                connection.starttls(context=ssl.create_default_context())
        if settings.username:
            connection.login(settings.username, settings.password)

        handing_off = True
        connection.send_message(message)
    except (smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError,
            smtplib.SMTPNotSupportedError, smtplib.SMTPHeloError) as error:
        raise MailRejected from error
    except OSError as error:
        if handing_off:
            raise MailUnconfirmed from error
        raise MailRejected from error
    finally:
        if connection is not None:
            # A dropped connection after acceptance does not undo the delivery.
            with suppress(OSError):
                connection.close()


def _deliver_via_brevo(settings, message):
    sender = message["From"].addresses[0]
    payload = {
        "sender": {"name": sender.display_name or "SubGuard", "email": sender.addr_spec},
        "to": [{"email": recipient.addr_spec} for recipient in message["To"].addresses],
        "subject": str(message["Subject"]),
        "textContent": message.get_content(),
    }
    request = Request(
        BREVO_EMAIL_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    request.add_unredirected_header("api-key", settings.api_key)
    try:
        with urlopen(request, timeout=10) as response:
            if response.status != 201:
                raise MailUnconfirmed
            return _message_id(response)
    except HTTPError as error:
        with suppress(OSError):
            error.close()
        if 400 <= error.code < 500 and error.code != 408:
            raise MailRejected(f"HTTP {error.code}") from error
        raise MailUnconfirmed from error
    except URLError as error:
        if isinstance(error.reason, ConnectionRefusedError):
            raise MailRejected from error
        raise MailUnconfirmed from error
    except OSError as error:
        raise MailUnconfirmed from error


def _message_id(response):
    read = getattr(response, "read", None)
    if read is None:
        return None
    try:
        return json.loads(read() or b"{}").get("messageId")
    except (ValueError, AttributeError, OSError):
        return None


def _event_name(value):
    # Brevo writes events as "hardBounces", "hard_bounce" and similar.
    name = str(value or "").replace("_", "").lower()
    return name[:-1] if name.endswith("s") and name != "clicks" else name


def _brevo_events(settings, message_id):
    query = urlencode({"messageId": message_id, "days": 1, "limit": 50})
    request = Request(f"{BREVO_EVENTS_URL}?{query}", headers={"Accept": "application/json"})
    request.add_unredirected_header("api-key", settings.api_key)
    with urlopen(request, timeout=10) as response:
        return json.loads(response.read() or b"{}").get("events", [])


def find_rejections(settings, message_ids, *, attempts=5, pause=2.0, sleep=time.sleep):
    """Return {message_id: reason} for emails Brevo accepted but then refused.

    Brevo answers "accepted" straight away and can reject the email a moment
    later, for example when the sender address is not verified. This checks
    each message for a few seconds. Anything still undecided afterwards is
    treated as sent, and later bounces only show in Brevo's logs.
    """
    pending = {message_id for message_id in message_ids if message_id}
    if not isinstance(settings, BrevoSettings) or not pending:
        return {}
    rejected = {}
    for attempt in range(attempts):
        if attempt:
            sleep(pause)
        for message_id in sorted(pending):
            try:
                events = _brevo_events(settings, message_id)
            except (OSError, ValueError):
                return rejected  # can't check now; never block sending on this
            names = {_event_name(event.get("event")): event for event in events}
            refusal = next((names[name] for name in BREVO_REJECTION_EVENTS if name in names), None)
            if refusal is not None:
                rejected[message_id] = refusal.get("reason") or _event_name(refusal.get("event"))
                pending.discard(message_id)
            elif names.keys() & BREVO_SETTLED_EVENTS:
                pending.discard(message_id)
        if not pending:
            break
    return rejected
