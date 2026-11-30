"""The one-off `flask renewal-summary` email to every user."""
from datetime import date, timedelta
from decimal import Decimal

from app.extensions import db
from app.models import ReminderDelivery, Subscription, User, UserPreferences
from app.services import renewal_summary

MAIL = {"MAIL_SERVER": "127.0.0.1", "MAIL_DEFAULT_SENDER": "SubGuard <reminders@example.com>", "MAIL_SECURITY": "none"}


def _user(email, reminder_days="unset"):
    user = User(email=email, password_hash="unused")
    db.session.add(user)
    db.session.flush()
    if reminder_days != "unset":
        db.session.add(UserPreferences(user_id=user.id, time_zone="UTC", reminder_days=reminder_days))
    return user


def _sub(user, name, days, **extra):
    values = {"price": Decimal("9.99"), "currency": "USD", "billing_cycle": "monthly", "category": "other", **extra}
    db.session.add(Subscription(user_id=user.id, name=name, next_renewal_date=date.today() + timedelta(days=days), **values))


def _seed(app):
    with app.app_context():
        alice = _user("alice@example.com")
        _sub(alice, "Far away", 40)
        _sub(alice, "Soon", 5)
        _sub(alice, "Trial", 10, subscription_type="trial_converts", price=Decimal("4.00"))
        _sub(alice, "Paused one", 2, status="paused")
        bob = _user("bob@example.com", reminder_days=7)
        _sub(bob, "Bob's plan", 60, subscription_type="trial_ends")
        _sub(_user("quiet@example.com", reminder_days=0), "Opted out", 3)
        _user("empty@example.com")
        _sub(_user("gone@example.com"), "Cancelled", 3, status="cancelled")
        db.session.commit()


def test_dry_run_counts_recipients_and_sends_nothing(app, monkeypatch):
    sent = []
    monkeypatch.setattr(renewal_summary, "deliver", lambda settings, message: sent.append(message))
    app.config.update(MAIL)
    _seed(app)

    result = app.test_cli_runner().invoke(args=["renewal-summary"])
    assert result.exit_code == 0, result.output
    assert "al***@example.com: 3 subscriptions" in result.output
    assert "bo***@example.com: 1 subscription\n" in result.output
    assert "2 users would get a summary email." in result.output
    assert "Nothing was sent." in result.output
    # Full addresses are never printed.
    assert "alice@example.com" not in result.output
    assert sent == []


def test_send_emails_each_active_user_once_and_keeps_normal_reminders(app, monkeypatch):
    sent = []
    monkeypatch.setattr(renewal_summary, "deliver", lambda settings, message: sent.append(message))
    app.config.update(MAIL)
    _seed(app)

    result = app.test_cli_runner().invoke(args=["renewal-summary", "--send"])
    assert result.exit_code == 0, result.output
    assert "Summary emails sent: 2. Failed: 0." in result.output
    assert sorted(message["To"] for message in sent) == ["alice@example.com", "bob@example.com"]

    alice = next(message for message in sent if message["To"] == "alice@example.com").get_content()
    # Soonest first; paused, cancelled and other users' subscriptions are left out.
    assert alice.index("Soon") < alice.index("Trial") < alice.index("Far away")
    assert "expected charge $9.99" in alice and "then $4.00/mo" in alice
    assert "Paused one" not in alice and "Bob's plan" not in alice and "Opted out" not in alice
    bob = next(message for message in sent if message["To"] == "bob@example.com").get_content()
    assert "free trial ends on" in bob and "no charge recorded" in bob

    # Nothing is recorded, so the usual reminder for each date still goes out.
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(ReminderDelivery)) == 0


def test_failures_are_reported(app, monkeypatch):
    def refuse(settings, message):
        raise renewal_summary.MailRejected("refused")

    monkeypatch.setattr(renewal_summary, "deliver", refuse)
    app.config.update(MAIL)
    _seed(app)
    result = app.test_cli_runner().invoke(args=["renewal-summary", "--send"])
    assert result.exit_code == 1
    assert "Summary emails sent: 0. Failed: 2." in result.output


def test_needs_email_settings(app):
    app.config.update(MAIL_SERVER=None, MAIL_DEFAULT_SENDER=None)
    result = app.test_cli_runner().invoke(args=["renewal-summary"])
    assert result.exit_code == 1 and "MAIL_SERVER" in result.output
