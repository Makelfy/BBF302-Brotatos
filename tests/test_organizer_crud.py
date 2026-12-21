"""NFR-05 automated tests for organizer_profile & follow CRUDs, DB constraints,
transactional approval, and complex queries Q-05 and Q-09.

Every write test runs inside `rollback_db_session()` so real PostgreSQL
constraints and SQL statements are verified with zero committed side effects.
"""
from __future__ import annotations

import os
import unittest

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

load_dotenv()

from crud.follow import (
    CannotFollowSelf,
    follow_organizer,
    get_follower_count,
    is_following,
    list_followed_organizers,
    list_most_followed_organizers,
    unfollow_organizer,
)
from crud.organizer_profile import (
    AlreadyApplied,
    apply_organizer,
    approve_organizer,
    get_organizer_profile,
    get_organizer_public_profile,
    list_organizer_public_events,
    list_organizers,
    list_pending_applications,
    suspend_organizer,
    update_organizer_profile,
    withdraw_application,
)
from crud.users import register_user
from tests._db_rollback import rollback_db_session

HAS_DB = bool(os.environ.get("DATABASE_URL"))


@unittest.skipUnless(HAS_DB, "DATABASE_URL is not configured")
class OrganizerAndFollowCrudTests(unittest.TestCase):
    def _make_user(self, conn, email: str, full_name: str, role: str = "user") -> dict:
        user = register_user(
            email=email,
            password="TestPassword123!",
            full_name=full_name,
        )
        if role != "user":
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE users SET role = %s WHERE user_id = %s",
                    (role, user["user_id"]),
                )
            user["role"] = role
        return user

    def test_apply_constraints_and_duplicate_rejection(self):
        with rollback_db_session() as conn:
            applicant = self._make_user(conn, "nfr05_apply@brotatos.test", "Applicant Test")

            # Blank display_name violates CHECK constraint organizer_profile_name_not_blank
            with self.assertRaises(psycopg.errors.CheckViolation):
                apply_organizer(applicant["user_id"], "   ")

            # Invalid contact_email violates CHECK constraint organizer_profile_email_format
            with self.assertRaises(psycopg.errors.CheckViolation):
                apply_organizer(
                    applicant["user_id"],
                    "Valid Studio",
                    contact_email="not-an-email",
                )

            # Valid application succeeds with status = 'pending'
            created = apply_organizer(
                applicant["user_id"],
                "  Valid Studio  ",
                bio="Live indie concerts",
                contact_email="studio@brotatos.test",
                website="https://studio.brotatos.test",
            )
            self.assertEqual(created["status"], "pending")
            self.assertEqual(created["display_name"], "Valid Studio")

            # Duplicate application raises AlreadyApplied (PK unique violation)
            with self.assertRaises(AlreadyApplied):
                apply_organizer(applicant["user_id"], "Second Studio")

            # Appears in pending admin queue
            pending_ids = [row["organizer_id"] for row in list_pending_applications()]
            self.assertIn(applicant["user_id"], pending_ids)

    def test_approve_requires_active_admin_and_promotes_role_transactionally(self):
        with rollback_db_session() as conn:
            applicant = self._make_user(conn, "nfr05_promo@brotatos.test", "Promo Applicant")
            regular_user = self._make_user(conn, "nfr05_nonadmin@brotatos.test", "Regular User")
            admin_user = self._make_user(conn, "nfr05_admin@brotatos.test", "Active Admin", role="admin")

            apply_organizer(applicant["user_id"], "Promo Events")

            # Non-admin cannot approve an organizer in SQL
            self.assertFalse(approve_organizer(applicant["user_id"], regular_user["user_id"]))
            still_pending = get_organizer_profile(applicant["user_id"])
            self.assertEqual(still_pending["status"], "pending")

            # Active admin approval verifies profile AND promotes users.role = 'organizer'
            self.assertTrue(approve_organizer(applicant["user_id"], admin_user["user_id"]))
            verified = get_organizer_profile(applicant["user_id"])
            self.assertEqual(verified["status"], "verified")
            self.assertIsNotNone(verified["verified_at"])
            self.assertEqual(verified["verified_by"], admin_user["user_id"])
            self.assertEqual(verified["user_role"], "organizer")

            # Verified organizer cannot withdraw application
            self.assertFalse(withdraw_application(applicant["user_id"]))

            # Admin can suspend and later re-approve
            self.assertTrue(suspend_organizer(applicant["user_id"]))
            self.assertEqual(get_organizer_profile(applicant["user_id"])["status"], "suspended")
            self.assertTrue(approve_organizer(applicant["user_id"], admin_user["user_id"]))
            self.assertEqual(get_organizer_profile(applicant["user_id"])["status"], "verified")

            # Organizer can edit own profile
            updated = update_organizer_profile(
                applicant["user_id"],
                "Promo Events Updated",
                bio="Updated bio",
                contact_email="contact@promo.test",
            )
            self.assertEqual(updated["display_name"], "Promo Events Updated")

            # Verify no uncommitted corruption leaks on direct query inside tx
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT role FROM users WHERE user_id = %s", (applicant["user_id"],))
                self.assertEqual(cur.fetchone()["role"], "organizer")

    def test_withdraw_pending_application(self):
        with rollback_db_session() as conn:
            applicant = self._make_user(conn, "nfr05_withdraw@brotatos.test", "Withdraw Applicant")
            apply_organizer(applicant["user_id"], "Temp Collective")
            self.assertTrue(withdraw_application(applicant["user_id"]))
            self.assertIsNone(get_organizer_profile(applicant["user_id"]))

    def test_follow_rules_and_constraints(self):
        with rollback_db_session() as conn:
            fan = self._make_user(conn, "nfr05_fan@brotatos.test", "Fan User")
            org_user = self._make_user(conn, "nfr05_org@brotatos.test", "Org User")
            admin_user = self._make_user(conn, "nfr05_admin2@brotatos.test", "Admin Two", role="admin")

            apply_organizer(org_user["user_id"], "Pending Org")

            # Cannot follow a pending (unverified) organizer
            self.assertFalse(follow_organizer(fan["user_id"], org_user["user_id"]))

            # Verify organizer
            self.assertTrue(approve_organizer(org_user["user_id"], admin_user["user_id"]))

            # Self-follow violates follow_no_self_chk -> CannotFollowSelf
            with self.assertRaises(CannotFollowSelf):
                follow_organizer(org_user["user_id"], org_user["user_id"])

            # Valid follow succeeds, duplicate is idempotent (ON CONFLICT DO NOTHING)
            self.assertTrue(follow_organizer(fan["user_id"], org_user["user_id"]))
            self.assertFalse(follow_organizer(fan["user_id"], org_user["user_id"]))
            self.assertTrue(is_following(fan["user_id"], org_user["user_id"]))
            self.assertEqual(get_follower_count(org_user["user_id"]), 1)

            followed_ids = [r["organizer_id"] for r in list_followed_organizers(fan["user_id"])]
            self.assertEqual(followed_ids, [org_user["user_id"]])

            # Unfollow works and second unfollow returns False
            self.assertTrue(unfollow_organizer(fan["user_id"], org_user["user_id"]))
            self.assertFalse(unfollow_organizer(fan["user_id"], org_user["user_id"]))
            self.assertFalse(is_following(fan["user_id"], org_user["user_id"]))

    def test_q05_and_q09_complex_queries_on_live_data(self):
        verified = list_organizers(status="verified")
        self.assertGreater(len(verified), 0, "Expected seeded verified organizers")

        sample_id = verified[0]["organizer_id"]
        profile = get_organizer_public_profile(sample_id)
        self.assertIsNotNone(profile)
        for key in (
            "follower_count",
            "upcoming_event_count",
            "past_event_count",
            "total_tickets_sold",
        ):
            self.assertIn(key, profile)
            self.assertGreaterEqual(profile[key], 0)

        events = list_organizer_public_events(sample_id)
        for ev in events:
            self.assertIn(ev["status"], ("published", "completed"))

        leaderboard = list_most_followed_organizers(limit=10, days=30)
        self.assertGreater(len(leaderboard), 0)
        self.assertLessEqual(len(leaderboard), 10)
        ranks = [row["follower_rank"] for row in leaderboard]
        self.assertEqual(ranks, sorted(ranks))
        counts = [row["follower_count"] for row in leaderboard]
        self.assertEqual(counts, sorted(counts, reverse=True))
        for row in leaderboard:
            self.assertLessEqual(row["recent_follows"], row["follower_count"])


if __name__ == "__main__":
    unittest.main()
