#!/usr/bin/env python3
"""Manueller Tabellencheck für ältere Registrierungsinstallationen."""

from sqlalchemy import inspect

from app import create_app, db
from app.models import Prospect


def run_migration():
    with create_app().app_context():
        if not inspect(db.engine).has_table(Prospect.__tablename__):
            db.create_all()
            print("Prospects-Tabelle wurde erstellt.")
        else:
            print("Prospects-Tabelle existiert bereits.")


if __name__ == "__main__":
    run_migration()
