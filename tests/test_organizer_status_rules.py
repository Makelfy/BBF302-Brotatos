"""FR-07 organizer status rules (Ömer Faruk Demir): rejecting applications, what a
suspended organizer can no longer do, and demoting an organizer to a normal user."""
from datetime import timedelta

import psycopg
import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import NOW, add_category, flashes, login, make_event  # noqa: F401

from app import app
from crud import admin_users, event as events, ticket_order
from crud.organizer_profile import (
    AlreadyApplied,
    apply_organizer,
    approve_organizer,
    get_organizer_profile,
    reject_organizer,
    suspend_organizer,
)
from crud.ticket_category import list_ticket_categories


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


@pytest.fixture
def buyer(make_user):
    return make_user()["user_id"]


def profile_status(user_id: int) -> str:
    return get_organizer_profile(user_id)["status"]


def event_row(event_id: int) -> tuple:
    return run_sql("SELECT title, status FROM event WHERE event_id = %(e)s", {"e": event_id})[0]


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
    make_profile(user_id, status="pending")
    with pytest.raises(psycopg.errors.CheckViolation) as exc:
        run_sql("UPDATE organizer_profile SET status = 'rejected' WHERE organizer_id = %(id)s", {"id": user_id})
    assert exc.value.diag.constraint_name == "organizer_profile_rejected_chk"


# ---------------------------------------------------------------- suspend

def test_suspended_organizer_cannot_change_events(client, org, make_event):  # noqa: F811
    published, venue_id = make_event(org)
    draft, _ = make_event(org, status="draft")
    category_id = run_sql("SELECT min(category_id) FROM category")[0][0]
    assert suspend_organizer(org)

    # SQL layer
    assert not events.update_event(published, org, venue_id, category_id, "Changed", None,
                                   NOW + timedelta(hours=5), NOW + timedelta(hours=6))
    assert not events.publish_event(draft, org)
    assert not events.publish_event(draft, None)  # not by an admin either: nobody could buy
    assert not events.delete_event(draft, org)

    # Pages
    login(client, org)
    assert client.get(f"/organizer/events/{published}/edit").status_code == 302
    assert any("profilin onaylı değil" in m for m in flashes(client))
    client.post(f"/organizer/events/{draft}/publish")
    client.post(f"/organizer/events/{draft}/delete")
    assert event_row(published) == ("Pytest Event", "published")
    assert event_row(draft) == ("Pytest Event", "draft")
    page = client.get("/organizer/events").get_data(as_text=True)
    assert "Profilin onaylı değil" in page and f"/organizer/events/{draft}/publish" not in page


def test_suspension_stops_sales_and_approval_restores_them(client, org, admin, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    category_id = add_category(event_id)
    pending = ticket_order.buy_tickets(buyer, event_id, {category_id: 1})
    paid = ticket_order.buy_tickets(buyer, event_id, {category_id: 1})
    assert ticket_order.pay_order(paid, buyer, "wallet")
    assert suspend_organizer(org)

    with pytest.raises(ticket_order.PurchaseError, match="bilet satışı durduruldu"):
        ticket_order.buy_tickets(buyer, event_id, {category_id: 1})
    assert not ticket_order.pay_order(pending, buyer, "wallet")
    assert ticket_order.refund_order(paid, buyer)              # buyers can still get their money back
    assert not list_ticket_categories(event_id)[0]["on_sale"]

    listed = {e["event_id"] for e in ticket_order.list_events_with_tickets_left()}
    feed = {e["event_id"] for e in events.personalized_feed(admin, limit=10_000)}
    assert event_id not in listed | feed
    assert f'/events/{event_id}"' not in client.get("/events").get_data(as_text=True)
    page = client.get(f"/events/{event_id}")                   # ticket holders can still open it
    assert page.status_code == 200 and "bilet satışı durduruldu" in page.get_data(as_text=True)

    assert approve_organizer(org, admin)
    assert ticket_order.pay_order(pending, buyer, "wallet")
    assert ticket_order.buy_tickets(buyer, event_id, {category_id: 1})
    assert event_id in {e["event_id"] for e in ticket_order.list_events_with_tickets_left()}


def test_suspended_organizer_can_still_cancel_and_refund(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    category_id = add_category(event_id)
    order_id = ticket_order.buy_tickets(buyer, event_id, {category_id: 2})
    assert ticket_order.pay_order(order_id, buyer, "wallet")
    assert suspend_organizer(org)
    login(client, org)
    client.post(f"/organizer/events/{event_id}/cancel")
    assert event_row(event_id)[1] == "cancelled"
    assert ticket_order.get_order(order_id, buyer)["status"] == "refunded"


def test_admin_can_still_edit_a_suspended_organizers_event(org, make_event):  # noqa: F811
    event_id, venue_id = make_event(org)
    category_id = run_sql("SELECT min(category_id) FROM category")[0][0]
    assert suspend_organizer(org)
    assert events.update_event(event_id, None, venue_id, category_id, "Fixed by admin", None,
                               NOW + timedelta(hours=5), NOW + timedelta(hours=6))
    assert event_row(event_id)[0] == "Fixed by admin"


# ---------------------------------------------------------------- demote

def test_demoting_an_organizer_suspends_the_profile(client, org, admin, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    category_id = add_category(event_id)
    login(client, admin)
    client.post(f"/admin/users/{org}/role", data={"role": "user"})
    assert any("profili askıya alındı" in m for m in flashes(client))

    profile = get_organizer_profile(org)
    assert (profile["user_role"], profile["status"]) == ("user", "suspended")
    with pytest.raises(ticket_order.PurchaseError):
        ticket_order.buy_tickets(buyer, event_id, {category_id: 1})

    # Coming back goes through approval, which restores role and profile together.
    assert admin_users.change_role(org, "organizer", admin) == "not_verified"
    assert approve_organizer(org, admin)
    profile = get_organizer_profile(org)
    assert (profile["user_role"], profile["status"]) == ("organizer", "verified")


def test_demoting_leaves_other_profiles_alone(make_user, make_profile, org, admin):
    pending_admin = make_user(role="admin")["user_id"]
    make_profile(pending_admin, status="pending")
    assert admin_users.change_role(pending_admin, "user", admin) == "ok"
    assert profile_status(pending_admin) == "pending"
    assert admin_users.change_role(org, "admin", admin) == "ok"
    assert profile_status(org) == "verified"
