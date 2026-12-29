"""Gemeinsame Flask-Umgebung für die Tests, ohne Produktionsdaten oder echte Dienste."""

import os
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from flask import Flask
from sqlalchemy import event, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from app import auth, db


class AppCase(unittest.TestCase):
    environment = {}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {
            'WALKING_BUSES': '',
            'REDIS_URL': 'redis://localhost:6379',
            'VAPID_KEY_STORAGE': os.path.join(tmp.name, 'keys.json'),
            **cls.environment,
        })
        env.start()
        cls.addClassCleanup(env.stop)

        # Erst nach dem Setzen des temporären Schlüsselpfads importieren.
        from app.routes import bp
        from app.services.push_service import VAPID_CONFIG
        cls.app = Flask('app')
        cls.app.config.update(TESTING=True, SECRET_KEY=auth.SECRET_KEY,
                              VAPID_PUBLIC_KEY=VAPID_CONFIG['public_key'])
        cls.app.register_blueprint(bp)

    def setUp(self):
        super().setUp()
        self.client = self.app.test_client()


class DatabaseCase(AppCase):
    """Jede Klasse nutzt eine eigene Datenbank im RAM oder ein eigenes PostgreSQL-Schema."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        url = make_url(os.getenv('TEST_TOKEN_DB', 'sqlite://'))
        cls.app.config['SQLALCHEMY_DATABASE_URI'] = url
        if url.get_backend_name() == 'postgresql':
            # Auch parallele Requests mit eigenen Verbindungen nutzen nur dieses Schema.
            cls.schema = 'wb_test_' + uuid4().hex
            cls.app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
                'connect_args': {'options': f'-csearch_path={cls.schema}'}
            }
        elif url.get_backend_name() != 'sqlite' or url.database not in (None, '', ':memory:'):
            raise ValueError('TEST_TOKEN_DB muss PostgreSQL oder SQLite im Arbeitsspeicher verwenden.')

        db.init_app(cls.app)
        with cls.app.app_context():
            engine = db.engine
            cls.addClassCleanup(engine.dispose)
            if engine.dialect.name == 'postgresql':
                with engine.begin() as conn:
                    conn.execute(CreateSchema(cls.schema))
                    cls.check_schema(conn)
                cls.addClassCleanup(cls.drop_test_schema, engine, cls.schema)
            else:
                with engine.begin() as conn:
                    conn.exec_driver_sql('PRAGMA foreign_keys=ON')
            db.create_all()

    @classmethod
    def check_schema(cls, conn):
        if conn.scalar(select(func.current_schema())) != cls.schema:
            raise RuntimeError('Kein isoliertes PostgreSQL-Testschema aktiv.')

    @staticmethod
    def drop_test_schema(engine, schema):
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))

    def setUp(self):
        super().setUp()
        ctx = self.app.app_context()
        ctx.push()
        self.addCleanup(ctx.pop)
        self.addCleanup(self.clear_test_data)

    def clear_test_data(self):
        # Auch explizite Commits und Änderungen anderer Verbindungen zurücknehmen.
        db.session.remove()
        with db.engine.begin() as conn:
            if conn.dialect.name == 'postgresql':
                self.check_schema(conn)
            for table in reversed(db.metadata.sorted_tables):
                conn.execute(table.delete())


@contextmanager
def capture_sql(*, selects_only=True):
    """Abfragen nur während der zu prüfenden Aktion erfassen."""
    statements = []

    def record(conn, cursor, statement, *args):
        if not selects_only or statement.startswith('SELECT'):
            statements.append(statement)

    event.listen(db.engine, 'before_cursor_execute', record)
    try:
        yield statements
    finally:
        event.remove(db.engine, 'before_cursor_execute', record)
