"""Einmalige lokale Umstellung und Löschfristen der Interessentenverwaltung."""

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from .models import Attempt, Child, Ticket, MailJob, MailAccount, SignupTicket, SignupEvent, db, now


def anniversary(stamp):
    day = datetime.fromtimestamp(stamp, timezone.utc)
    try:
        anniversary_day = day.replace(year=day.year + 1)
    except ValueError:  # 29. Februar
        anniversary_day = day.replace(year=day.year + 1, day=28)
    return int(anniversary_day.timestamp())


def upgrade():
    """Nur die alte Registrierungsdatenbank lesen, niemals die Betriebsdatenbank."""
    with db.engine.begin() as conn:
        ops = Operations(MigrationContext.configure(conn))
        for table, field, kind in (
            ("mail_account", "last_review", sa.BigInteger()),
            ("mail_job", "review", sa.String(12)),
        ):
            if field not in {col["name"] for col in sa.inspect(conn).get_columns(table)}:
                ops.add_column(table, sa.Column(field, kind))
        columns = {col["name"] for col in sa.inspect(conn).get_columns("child")}
        if "symbol" not in columns:
            ops.add_column("child", sa.Column("symbol", sa.String(16)))
        if "whatsapp" not in {col["name"] for col in sa.inspect(conn).get_columns("settings")}:
            ops.add_column("settings", sa.Column("whatsapp", sa.Text()))
        if "participant" not in columns:
            return

        metadata = sa.MetaData()
        old = sa.Table("child", metadata, autoload_with=conn)
        lines = metadata.tables["line"]
        buses = sa.Table("sync", metadata, autoload_with=conn)
        names = {b["id"]: b["name"] for b in (conn.scalar(sa.select(buses.c.buses)) or [])}
        routes = {r.id: r.draft["name"] for r in conn.execute(lines.select())}
        ops.add_column("child", sa.Column("closed_line", sa.String(100)))
        ops.add_column("child", sa.Column("expires", sa.BigInteger()))

        stamp = now()
        for row in conn.execute(old.select()).mappings().all():
            form = dict(row["form"] or {})
            if not form.get("first") and row["display"]:
                form["first"] = row["display"]
            closed = row["archived"]
            label = routes.get(row["line"]) or names.get(row["bus"])
            if closed is None and (
                row["line"] is not None or row["participant"] is not None or row["transfer"]
            ):
                closed = stamp
            if closed is not None:
                status = (
                    "Abgesagt"
                    if row["status"] == "Abgesagt"
                    else "Zugeordnet" if row["line"] else "Altbestand"
                )
            else:
                status = (
                    "Warteliste"
                    if row["needs_route"]
                    else "Neu" if row["status"] == "Neu" else "Kontaktiert"
                )
            conn.execute(
                Child.__table__.update()
                .where(Child.id == row["id"])
                .values(
                    form=form,
                    status=status,
                    archived=closed,
                    closed_line=label if closed else None,
                    expires=anniversary(closed) if closed is not None else None,
                    version=row["version"] + 1,
                )
            )
        with ops.batch_alter_table("child") as batch:
            for field in (
                "needs_route",
                "participant",
                "transfer",
                "display",
                "bus",
                "stop",
                "review",
                "dismissed",
            ):
                batch.drop_column(field)
        with ops.batch_alter_table("line") as batch:
            batch.drop_column("bus")
        ops.drop_table("sync")
        ops.drop_table("handled")


def cleanup():
    stamp = now()
    SignupTicket.query.filter(SignupTicket.created <= stamp - 3600).delete()
    SignupEvent.query.filter(SignupEvent.created <= stamp - 86400).delete()
    MailAccount.query.filter(MailAccount.expires <= stamp).update(
        {"proof": None, "pending": None, "expires": None}
    )
    MailJob.query.filter(MailJob.sent <= stamp - 86400).delete()
    MailJob.query.filter(MailJob.child_id.in_(db.select(Child.id).where(Child.expires <= stamp))).delete(
        synchronize_session=False
    )
    Child.query.filter(Child.expires <= stamp).delete()
    Ticket.query.filter(Ticket.until <= stamp).delete()
    Attempt.query.filter(Attempt.at <= stamp - 300).delete()
    db.session.commit()
