"""Produktionsstart vor Gunicorn."""

from app import create_app
from app.database_setup import prepare_database
from app.startup import check_settings


if __name__ == "__main__":
    check_settings('web')
    with create_app().app_context():
        prepare_database()
