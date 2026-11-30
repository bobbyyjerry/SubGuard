"""Run reminder checks independently of the Flask web process."""
from datetime import datetime, timezone

import click
from apscheduler.schedulers.blocking import BlockingScheduler
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import inspect

from .extensions import db
from .models import ReminderDelivery, UserPreferences
from .services.mail import mail_settings_from_config
from .services.reminders import send_due_reminders


def _scan(app, settings, lead_days):
    with app.app_context():
        sent, failed = send_due_reminders(settings, lead_days)
    click.echo(f"Reminders sent: {sent}. Failed or unconfirmed: {failed}.")
    return failed


@click.command("reminders")
@click.option("--once", is_flag=True, help="Send due reminders once and exit.")
@with_appcontext
def reminders_command(once):
    """Run the email reminder worker."""
    app = current_app._get_current_object()
    try:
        settings = mail_settings_from_config(app.config)
    except ValueError as error:
        raise click.ClickException(str(error)) from None
    try:
        lead_days = int(app.config["REMINDER_DAYS"])
    except (ValueError, TypeError):
        lead_days = 0
    if not 1 <= lead_days <= 30:
        raise click.ClickException("REMINDER_DAYS must be an integer from 1 to 30.")
    schema = inspect(db.engine)
    if not all(schema.has_table(model.__tablename__) for model in (ReminderDelivery, UserPreferences)):
        raise click.ClickException("Run flask init-db to create the reminder and preference tables.")
    columns = {column["name"] for column in schema.get_columns("subscriptions")}
    if not {"billing_anchor_date", "trial_start_date"} <= columns:
        raise click.ClickException("Run flask init-db to update the subscriptions table.")

    if once:
        if _scan(app, settings, lead_days):
            raise click.ClickException("Some reminders could not be confirmed.")
        return

    scheduler = BlockingScheduler(timezone=timezone.utc)
    scheduler.add_job(
        _scan,
        "interval",
        args=(app, settings, lead_days),
        minutes=15,
        next_run_time=datetime.now(timezone.utc),
        coalesce=True,
        max_instances=1,
        misfire_grace_time=900,
    )
    click.echo(f"Checking for reminders every 15 minutes. The default lead time is {lead_days} days.")
    try:
        scheduler.start()
    except KeyboardInterrupt:
        pass
    finally:
        if scheduler.running:
            scheduler.shutdown()


def _masked(email):
    name, _, domain = email.partition("@")
    return f"{name[:2]}***@{domain}"


@click.command("renewal-summary")
@click.option("--send", is_flag=True, help="Actually send the emails. Without it, only show who would get one.")
@with_appcontext
def renewal_summary_command(send):
    """Email every user a one-off list of their upcoming renewals."""
    from .services.mail import mail_settings_from_config
    from .services.renewal_summary import build_summaries, send_summaries

    app = current_app._get_current_object()
    try:
        settings = mail_settings_from_config(app.config)
    except ValueError as error:
        raise click.ClickException(str(error)) from None

    summaries = build_summaries(settings.sender)
    for email, count, _message in summaries:
        click.echo(f"  {_masked(email)}: {count} subscription{'s' if count != 1 else ''}")
    click.echo(f"{len(summaries)} user{'s' if len(summaries) != 1 else ''} would get a summary email.")
    if not send:
        click.echo("Nothing was sent. Add --send to send these emails.")
        return
    sent, failed = send_summaries(settings, summaries)
    click.echo(f"Summary emails sent: {sent}. Failed: {failed}.")
    if failed:
        raise click.ClickException("Some summary emails could not be sent.")
