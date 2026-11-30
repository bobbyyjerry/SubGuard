"""A one-off email listing each user's upcoming renewals and trial endings.

Unlike the daily reminders, this is sent only when the site owner runs
`flask renewal-summary --send`. It does not record anything, so the usual
reminder for each date is still sent when that date comes close.
Users who turned reminders off in Settings are skipped.
"""
from collections import defaultdict
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

from ..extensions import db
from ..models import Subscription, User, UserPreferences
from ..template_helpers import cycle_suffix, money, nice_date
from .mail import MailRejected, MailUnconfirmed, deliver, find_rejections
from .renewals import advance_all_renewals
from .timezones import utc_now


def _line(subscription):
    when = nice_date(subscription.next_renewal_date)
    if not subscription.is_trial:
        return f"- {subscription.name}: renews on {when}, expected charge {money(subscription.price, subscription.currency)}."
    if subscription.converts_to_paid:
        price = f"{money(subscription.price, subscription.currency)}{cycle_suffix(subscription.billing_cycle)}"
        return f"- {subscription.name}: free trial ends on {when}, then {price}."
    return f"- {subscription.name}: free trial ends on {when}, with no charge recorded."


def _message(email, subscriptions, sender):
    message = EmailMessage()
    message["From"] = sender
    message["To"] = email
    message["Subject"] = "SubGuard: your upcoming renewals"
    message["Date"] = format_datetime(datetime.now(timezone.utc))
    message["Message-ID"] = make_msgid(domain=message["From"].addresses[0].domain)
    lines = ["Here is what is coming up in your SubGuard account:", ""]
    lines += [_line(subscription) for subscription in subscriptions]
    lines += [
        "",
        "Amounts are estimates based on what you entered.",
        "You will still get the usual reminder shortly before each date.",
        "To stop reminder emails, turn them off in SubGuard's Settings.",
    ]
    message.set_content("\n".join(lines) + "\n")
    return message


def build_summaries(sender, *, now=None):
    """Return (email, subscription count, message) for each user who should get one."""
    now = utc_now() if now is None else now
    advance_all_renewals(now)  # so every date shown is the next one, not a past one
    rows = db.session.execute(
        db.select(User.email, Subscription)
        .join(Subscription, Subscription.user_id == User.id)
        .outerjoin(UserPreferences, UserPreferences.user_id == User.id)
        .where(
            Subscription.status == "active",
            # reminder_days 0 means the user turned reminder emails off.
            (UserPreferences.reminder_days.is_(None)) | (UserPreferences.reminder_days != 0),
        )
        .order_by(User.id, Subscription.next_renewal_date, Subscription.id)
    )
    by_email = defaultdict(list)
    for email, subscription in rows:
        by_email[email].append(subscription)
    return [(email, len(subs), _message(email, subs, sender)) for email, subs in by_email.items()]


def send_summaries(settings, summaries):
    sent = failed = 0
    message_ids = []
    for _email, _count, message in summaries:
        try:
            message_id = deliver(settings, message)
        except (MailRejected, MailUnconfirmed):
            failed += 1
        else:
            sent += 1
            message_ids.append(message_id)
    # Emails Brevo accepted and then refused did not go out.
    refused = len(find_rejections(settings, message_ids))
    return sent - refused, failed + refused
