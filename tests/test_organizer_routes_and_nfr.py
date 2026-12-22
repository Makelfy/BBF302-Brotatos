"""NFR-05 automated Flask route, RBAC (NFR-02), security header, responsive
viewport (NFR-03), and accessibility (NFR-08) tests.
"""
from __future__ import annotations

import os
import unittest

from dotenv import load_dotenv

load_dotenv()

os.environ.setdefault("FLASK_SECRET_KEY", "test-secret-key-for-nfr05-suite")

from app import app
from crud.organizer_profile import list_organizers
from crud.users import authenticate

HAS_DB = bool(os.environ.get("DATABASE_URL"))


@unittest.skipUnless(HAS_DB, "DATABASE_URL is not configured")
class OrganizerRoutesAndNfrTests(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()

    def _login_as(self, email: str) -> dict:
        user = authenticate(email, "Brotatos123!")
        self.assertIsNotNone(user, f"Demo account {email} must exist in database")
        with self.client.session_transaction() as sess:
            sess["user_id"] = user["user_id"]
        return user

    def test_public_routes_security_headers_and_a11y_markup(self):
        for path in ("/", "/organizers", "/organizers/top", "/login"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"GET {path} failed")
            # NFR-02 security headers
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(
                resp.headers.get("Referrer-Policy"),
                "strict-origin-when-cross-origin",
            )
            html = resp.get_data(as_text=True)
            # NFR-03 responsive viewport meta tag
            self.assertIn('name="viewport"', html)
            # NFR-08 accessibility landmarks & skip link
            self.assertIn('class="skip-link"', html)
            self.assertIn('id="main-content"', html)
            self.assertIn('aria-label="Ana menü"', html)

        # NFR-02 session cookie flags
        self.assertTrue(app.config.get("SESSION_COOKIE_HTTPONLY"))
        self.assertEqual(app.config.get("SESSION_COOKIE_SAMESITE"), "Lax")

    def test_organizer_detail_page_and_custom_404(self):
        verified = list_organizers(status="verified")
        self.assertGreater(len(verified), 0)
        org_id = verified[0]["organizer_id"]

        resp = self.client.get(f"/organizers/{org_id}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(verified[0]["display_name"], resp.get_data(as_text=True))

        missing = self.client.get("/organizers/999999999")
        self.assertEqual(missing.status_code, 404)
        body = missing.get_data(as_text=True)
        self.assertIn("Sayfa bulunamadı", body)
        self.assertIn('role="alert"', body)

    def test_protected_routes_require_login(self):
        for path in ("/organizers/me", "/following", "/admin/organizers"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 302, f"Expected redirect for anonymous GET {path}")
            self.assertIn("/login", resp.headers["Location"])

    def test_admin_routes_return_403_for_non_admin_and_200_for_admin(self):
        self._login_as("user@brotatos.test")
        for method, path in (
            ("get", "/admin/organizers"),
            ("post", "/admin/organizers/1/approve"),
            ("post", "/admin/organizers/1/suspend"),
        ):
            resp = getattr(self.client, method)(path)
            self.assertEqual(resp.status_code, 403, f"Expected 403 for user {method.upper()} {path}")
            self.assertIn("Erişim yetkin yok", resp.get_data(as_text=True))

        self._login_as("admin@brotatos.test")
        for path in (
            "/admin/organizers",
            "/admin/organizers?status=pending",
            "/admin/organizers?status=verified",
            "/admin/organizers?status=suspended",
        ):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Admin GET {path} failed")

    def test_non_verified_organizer_hidden_from_public_visible_to_admin(self):
        pending = list_organizers(status="pending")
        if not pending:
            self.skipTest("No pending organizer in database")
        pending_id = pending[0]["organizer_id"]

        # Anonymous gets 404
        self.assertEqual(self.client.get(f"/organizers/{pending_id}").status_code, 404)

        # Admin gets 200
        self._login_as("admin@brotatos.test")
        self.assertEqual(self.client.get(f"/organizers/{pending_id}").status_code, 200)

    def test_open_redirect_blocked_on_unfollow(self):
        self._login_as("user@brotatos.test")
        resp = self.client.post(
            "/organizers/999999999/unfollow",
            headers={"Referer": "https://evil.example/phish"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("evil.example", resp.headers["Location"])
        self.assertTrue(resp.headers["Location"].endswith("/following"))


if __name__ == "__main__":
    unittest.main()
