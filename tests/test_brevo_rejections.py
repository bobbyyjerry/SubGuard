"""Emails Brevo accepts and then refuses are counted as failures, not sent."""
import json
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from app.extensions import db
from app.models import ReminderDelivery, Subscription, User
from app.services import mail, reminders, renewal_summary

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
SENDER = "SubGuard <sender@example.com>"
BREVO = mail.BrevoSettings(SENDER, "test-brevo-key")


def _response(body, status=200):
    return nullcontext(SimpleNamespace(status=status, read=lambda: json.dumps(body).encode()))


def _fake_events(timeline):
    """timeline: {message_id: [events seen on check 1, events seen on check 2, ...]}"""
    calls = {}

    def fake_urlopen(request, timeout):
        assert request.get_header("Api-key") == "test-brevo-key"
        message_id = parse_qs(urlparse(request.full_url).query)["messageId"][0]
        seen = calls.get(message_id, 0)
        calls[message_id] = seen + 1
        steps = timeline[message_id]
        names = steps[min(seen, len(steps) - 1)]
        return _response({"events": [{"event": name, "messageId": message_id, "reason": f"{name} reason"} for name in names]})

    return fake_urlopen, calls


def test_brevo_message_id_is_returned_after_sending(monkeypatch):
    monkeypatch.setattr(mail, "urlopen", lambda request, timeout: _response({"messageId": "<abc@relay>"}, 201))
    message = renewal_summary._message("owner@example.com", [], SENDER)
    assert mail.deliver(BREVO, message) == "<abc@relay>"


def test_find_rejections_waits_for_each_email_to_settle(monkeypatch):
    fake, calls = _fake_events({
        "refused": [["requests", "error"]],
        "fine": [["requests"], ["requests", "delivered"]],
        "bounced": [["requests"], ["requests", "hardBounces"]],
        "slow": [["requests"]],
    })
    monkeypatch.setattr(mail, "urlopen", fake)
    pauses = []
    rejected = mail.find_rejections(BREVO, ["refused", "fine", "bounced", "slow", None], attempts=3, sleep=pauses.append)

    assert rejected == {"refused": "error reason", "bounced": "hardBounces reason"}
    assert calls == {"refused": 1, "fine": 2, "bounced": 2, "slow": 3}  # stops checking settled emails
    assert len(pauses) == 2


def test_find_rejections_never_blocks_sending(monkeypatch):
    def broken(request, timeout):
        raise OSError("network down")

    monkeypatch.setattr(mail, "urlopen", broken)
    assert mail.find_rejections(BREVO, ["a"], sleep=lambda seconds: None) == {}
    # Nothing to check for SMTP or without message IDs.
    smtp = mail.MailSettings("127.0.0.1", 1025, "none", SENDER)
    assert mail.find_rejections(smtp, ["a"]) == {}
    assert mail.find_rejections(BREVO, [None]) == {}


def _due_subscriptions(app, count):
    with app.app_context():
        owner = User(email="owner@example.com", password_hash="unused")
        db.session.add(owner)
        db.session.flush()
        for number in range(count):
            db.session.add(Subscription(
                user_id=owner.id, name=f"Plan {number}", price=Decimal("5.00"), currency="USD",
                billing_cycle="monthly", category="other", next_renewal_date=NOW.date() + timedelta(days=2),
            ))
        db.session.commit()


def test_refused_reminders_count_as_failed_and_retry_next_run(app, monkeypatch):
    _due_subscriptions(app, 2)
    ids = iter(["<first>", "<second>", "<third>"])
    monkeypatch.setattr(reminders, "deliver", lambda settings, message: next(ids))
    monkeypatch.setattr(reminders, "find_rejections", lambda settings, handed_over: {"<second>": "sender not valid"})

    with app.app_context():
        assert reminders.send_due_reminders(BREVO, 3, now=NOW) == (1, 1)
        kept = db.session.scalars(db.select(ReminderDelivery)).all()
        assert len(kept) == 1 and kept[0].sent_at is not None

    # The refused one is tried again on the next run; the delivered one is not.
    monkeypatch.setattr(reminders, "find_rejections", lambda settings, handed_over: {})
    with app.app_context():
        assert reminders.send_due_reminders(BREVO, 3, now=NOW) == (1, 0)
        assert db.session.scalar(db.select(db.func.count()).select_from(ReminderDelivery)) == 2


def test_refused_summaries_count_as_failed(monkeypatch):
    ids = iter(["<a>", "<b>", "<c>"])
    monkeypatch.setattr(renewal_summary, "deliver", lambda settings, message: next(ids))
    monkeypatch.setattr(renewal_summary, "find_rejections", lambda settings, message_ids: {"<b>": "blocked"})
    summaries = [(f"user{n}@example.com", 1, renewal_summary._message(f"user{n}@example.com", [], SENDER)) for n in range(3)]
    assert renewal_summary.send_summaries(BREVO, summaries) == (2, 1)
