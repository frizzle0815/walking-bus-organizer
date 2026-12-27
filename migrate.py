"""Produktionsstart vor Gunicorn."""

from app import create_app
from app.database_setup import prepare_database


if __name__ == "__main__":
    with create_app().app_context():
        prepare_database()
