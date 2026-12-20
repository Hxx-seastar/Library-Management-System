"""pytest 公共夹具：每个用例使用独立的临时数据库。"""
import os
import tempfile

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.db import get_db


@pytest.fixture
def app():
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    app = create_app({
        "TESTING": True,
        "DATABASE": path,
        "BACKUP_DIR": tempfile.mkdtemp(prefix="lib_backup_"),
        "SECRET_KEY": "test-secret",
    })
    yield app
    if os.path.exists(path):
        os.remove(path)


@pytest.fixture
def db(app):
    with app.app_context():
        yield get_db()


@pytest.fixture
def client(app):
    return app.test_client()


class AuthActions:
    def __init__(self, client):
        self._client = client

    def login(self, username="admin", password="admin123"):
        return self._client.post(
            "/login", data={"username": username, "password": password}, follow_redirects=True)

    def logout(self):
        return self._client.get("/logout")


@pytest.fixture
def auth(client):
    return AuthActions(client)


def make_user(db, username="reader_test", role="student", status="active", password="test123456"):
    cur = db.execute(
        "INSERT INTO users (username, password_hash, name, role, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, datetime('now', 'localtime'))",
        (username, generate_password_hash(password), username, role, status),
    )
    db.commit()
    return cur.lastrowid


def book_id_by_isbn(db, isbn):
    return db.execute("SELECT id FROM books WHERE isbn = ?", (isbn,)).fetchone()["id"]


def user_id_by_name(db, username):
    return db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()["id"]
