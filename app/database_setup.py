"""Gemeinsamer Datenbankstart für Gunicorn und den lokalen Flask-Server."""

from pathlib import Path

from flask_migrate import init, migrate, upgrade
from sqlalchemy import inspect, text

from . import db
from .init_buses import init_walking_buses


def prepare_database(*, development=False):
    inspector = inspect(db.engine)
    if inspector.has_table("alembic_version"):
        with db.engine.connect() as connection:
            version = connection.scalar(text("SELECT version_num FROM alembic_version"))
            print(f"Found existing database with version: {version}")
    else:
        print("Fresh database detected.")

    if not Path("migrations").is_dir():
        init()

    # Erst vorhandene Revisionen anwenden. Nur der Entwicklungsstart darf
    # für noch fehlende Modelltabellen eine neue Revision erzeugen.
    upgrade()
    if development:
        tables = set(inspect(db.engine).get_table_names())
        if not tables.issuperset(db.metadata.tables):
            migrate()
            upgrade()

    init_walking_buses()
