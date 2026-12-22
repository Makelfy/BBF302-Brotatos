"""FR-07 organizer status rules (Ömer Faruk Demir): rejecting applications."""
import psycopg
import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import login

from app import app
from crud.organizer_profile import (
    AlreadyApplied,
    apply_organizer,
    approve_organizer,
    get_organizer_profile,
    reject_organizer,
    suspend_organizer,
)


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture
def org(make_user, make_profile):
    user = make_user(role="organizer")
    make_profile(user["user_id"])
    return user["user_id"]


@pytest.fixture
def admin(make_user):
    return make_user(role="admin")["user_id"]


def profile_status(user_id: int) -> str:
    return get_organizer_profile(user_id)["status"]


# ---------------------------------------------------------------- reject

def test_reject_keeps_history_and_blocks_reapplying(client, make_user, admin):
    applicant = make_user()["user_id"]
    apply_organizer(applicant, "Pytest Applicant")
    login(client, admin)
    client.post(f"/admin/organizers/{applicant}/reject", data={"reason": "Eksik bilgi"})

    profile = get_organizer_profile(applicant)
    assert (profile["status"], profile["rejected_by"], profile["rejection_reason"]) == (
        "rejected", admin, "Eksik bilgi")
    assert profile["rejected_at"] is not None and profile["user_role"] == "user"
    with pytest.raises(AlreadyApplied):
        apply_organizer(applicant, "Second try")
    assert "Eksik bilgi" in client.get("/admin/organizers?status=rejected").get_data(as_text=True)

    login(client, applicant)
    assert "Eksik bilgi" in client.get("/organizers/me").get_data(as_text=True)

    # An admin can change the decision later; the rejection stays on record.
    assert approve_organizer(applicant, admin)
    profile = get_organizer_profile(applicant)
    assert (profile["status"], profile["user_role"]) == ("verified", "organizer")
    assert profile["rejected_at"] is not None


def test_only_pending_can_be_rejected_and_only_by_an_admin(client, make_user, org, admin):
    applicant = make_user()["user_id"]
    apply_organizer(applicant, "Pytest Applicant")
    assert not reject_organizer(applicant, admin_id=org)
    assert not reject_organizer(org, admin_id=admin)          # already verified
    assert not suspend_organizer(applicant)                   # pending: reject, not suspend
    login(client, org)
    assert client.post(f"/admin/organizers/{applicant}/reject").status_code == 403
    login(client, admin)
    client.post(f"/admin/organizers/{applicant}/reject", data={"reason": "x" * 501})
    assert profile_status(applicant) == "pending"


def test_rejected_status_needs_a_time(make_user, make_profile):
    user_id = make_user()["user_id"]
    with pytest.raises(psycopg.errors.CheckViolation) as exc:
        make_profile(user_id, status="rejected")
    assert exc.value.diag.constraint_name == "organizer_profile_rejected_chk"
