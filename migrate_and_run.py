"""Lokaler Entwicklungsstart mit Flask."""

from app import create_app
from app.database_setup import prepare_database


if __name__ == "__main__":
    app = create_app()
    with app.app_context():
        prepare_database(development=True)
    app.run(host="0.0.0.0", port=8000)
