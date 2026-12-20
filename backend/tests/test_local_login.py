import unittest
from uuid import uuid4

from argon2 import PasswordHasher
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.local_login import router
from backend.core.session import api_session

app = FastAPI()
app.include_router(router)


class LocalLoginTest(unittest.TestCase):
    def setUp(self):
        self.username = f"auth-test-{uuid4()}"
        self.password = uuid4().hex
        with api_session() as db:
            self.user_id = db.execute(text("""
                INSERT INTO oss.user_account (username, password_hash)
                VALUES (:username, :password_hash) RETURNING user_id
            """), {"username": self.username, "password_hash": PasswordHasher().hash(self.password)}).scalar_one()
        self.client = TestClient(app)

    def tearDown(self):
        with api_session() as db:
            db.execute(text("DELETE FROM oss.user_account WHERE user_id = :user_id"), {"user_id": self.user_id})

    def test_login_restore_and_logout(self):
        result = self.client.post("/auth/login", json={"username": self.username, "password": self.password})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        token = result.json()["token"]
        self.assertNotIn("password_hash", result.json())
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.client.get("/auth/session", headers=headers).json()["username"], self.username)
        self.assertEqual(self.client.post("/auth/logout", headers=headers).status_code, 204)
        self.assertEqual(self.client.get("/auth/session", headers=headers).status_code, 401)

    def test_failed_logins_lock_account(self):
        for _ in range(5):
            response = self.client.post("/auth/login", json={"username": self.username, "password": "wrong"})
            self.assertEqual(response.status_code, 401)
        response = self.client.post("/auth/login", json={"username": self.username, "password": self.password})
        self.assertEqual(response.status_code, 401)

    def test_inactive_user_and_expired_session_are_rejected(self):
        login = self.client.post("/auth/login", json={"username": self.username, "password": self.password})
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        with api_session() as db:
            db.execute(text("UPDATE oss.user_account SET is_active = false WHERE user_id = :id"), {"id": self.user_id})
        self.assertEqual(self.client.get("/auth/session", headers=headers).status_code, 401)

        self.assertEqual(
            self.client.post("/auth/login", json={"username": self.username, "password": self.password}).status_code,
            401,
        )
        with api_session() as db:
            db.execute(text("UPDATE oss.user_account SET is_active = true WHERE user_id = :id"), {"id": self.user_id})
            db.execute(text("""
                UPDATE oss.user_session SET created_at = now() - interval '2 hours',
                expires_at = now() - interval '1 hour' WHERE user_id = :id
            """), {"id": self.user_id})
        self.assertEqual(self.client.get("/auth/session", headers=headers).status_code, 401)

    def test_invalid_stored_hash_reports_service_error(self):
        with api_session() as db:
            db.execute(text("UPDATE oss.user_account SET password_hash = 'invalid' WHERE user_id = :id"), {"id": self.user_id})
        response = self.client.post("/auth/login", json={"username": self.username, "password": self.password})
        self.assertEqual(response.status_code, 503)
