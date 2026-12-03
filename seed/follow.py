"""Seeder for the follow table. Responsible member: Ömer Faruk Demir.

Population plan (Milestone 2, section 7 & Q-09):
  - ~3,000 random user -> verified organizer pairs.
  - Only verified organizers are followed; duplicates skipped by UNIQUE; nobody
    follows themselves (CHECK user_id <> organizer_id).
  - Popular organizers get more followers: if `event` is populated, organizers
    with more events get proportionally higher follow weights so event volume and
    follower counts stay consistent across Q-05 and Q-09; otherwise falls back to
    a Zipf popularity curve.
  - ~30% of follows occur within the last 30 days so Q-09's recent-growth metric
    has realistic variation.
  - Matches the `seed/__main__.py` interface: `seed_follows(cur, fake, rng)`.
"""

from __future__ import annotations

import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from faker import Faker

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import get_connection

STANDALONE_SEED = 309  # Matches BASE_SEED (302) + index 7 in seed/__main__.py
TOTAL_FOLLOWS = 3000
RECENT_30D_SHARE = 0.30
DEMO_USER_EMAIL = "user@brotatos.test"
DEMO_ORGANIZER_EMAIL = "organizer@brotatos.test"

INSERT_SQL = """
    INSERT INTO follow (user_id, organizer_id, followed_at)
    VALUES (%(user_id)s, %(organizer_id)s, %(followed_at)s)
    ON CONFLICT (user_id, organizer_id) DO NOTHING
"""


def _sample_followed_at(
    *,
    user_created_at: datetime,
    org_verified_at: datetime | None,
    org_applied_at: datetime,
    now: datetime,
    rng: random.Random,
) -> datetime:
    org_ready_at = org_verified_at or org_applied_at
    earliest = min(max(user_created_at, org_ready_at), now)
    thirty_days_ago = now - timedelta(days=30)

    if earliest < thirty_days_ago and rng.random() < RECENT_30D_SHARE:
        start = thirty_days_ago
    else:
        start = earliest

    span_seconds = max(0, int((now - start).total_seconds()))
    if span_seconds == 0:
        return now
    return start + timedelta(seconds=rng.randint(0, span_seconds))


def _organizer_weights(
    verified_orgs: list[tuple],
    rng: random.Random,
) -> tuple[list[int], list[float]]:
    """Return (organizer_ids, weights) aligned with event popularity when available."""
    has_events = any(org[4] > 0 for org in verified_orgs)

    if has_events:
        # Align popularity with event counts from seed/event.py (plus a baseline of 1).
        ordered = sorted(verified_orgs, key=lambda o: (-o[4], o[0]))
        max_events = max(o[4] for o in ordered)
        org_ids = [o[0] for o in ordered]
        weights = []
        for _oid, email, _v_at, _a_at, event_count in ordered:
            base = (event_count + 1) ** 1.15
            if email == DEMO_ORGANIZER_EMAIL:
                base = max(base, (max_events * 0.6 + 1) ** 1.15)
            weights.append(base)
        return org_ids, weights

    # Fallback before seed/event.py runs: Zipf popularity curve.
    ranked = list(verified_orgs)
    rng.shuffle(ranked)
    demo_idx = next(
        (i for i, o in enumerate(ranked) if o[1] == DEMO_ORGANIZER_EMAIL),
        None,
    )
    if demo_idx is not None:
        demo_org = ranked.pop(demo_idx)
        ranked.insert(min(2, len(ranked)), demo_org)

    org_ids = [o[0] for o in ranked]
    weights = [1.0 / ((rank + 1) ** 0.85) for rank in range(len(org_ids))]
    return org_ids, weights


def build_follows(
    rng: random.Random,
    users: list[tuple],
    verified_orgs: list[tuple],
    *,
    target_count: int = TOTAL_FOLLOWS,
) -> list[dict]:
    now = datetime.now(timezone.utc)
    user_created_map = {u[0]: u[2] for u in users}
    org_meta_map = {o[0]: (o[2], o[3]) for o in verified_orgs}
    verified_org_set = set(org_meta_map)

    max_possible = sum(
        len(verified_org_set) - (1 if u[0] in verified_org_set else 0)
        for u in users
    )
    goal = min(target_count, max_possible)
    if goal == 0:
        return []

    ranked_org_ids, org_weights = _organizer_weights(verified_orgs, rng)
    seen: set[tuple[int, int]] = set()
    rows: list[dict] = []

    # Give the demo regular user a handful of follows while leaving others unfollowed.
    demo_user = next((u for u in users if u[1] == DEMO_USER_EMAIL), None)
    if demo_user is not None:
        demo_user_id = demo_user[0]
        demo_candidates = [oid for oid in ranked_org_ids if oid != demo_user_id]
        demo_cap = (
            max(0, len(demo_candidates) - 1)
            if len(demo_candidates) > 1
            else len(demo_candidates)
        )
        for oid in demo_candidates[: min(6, demo_cap, goal)]:
            seen.add((demo_user_id, oid))
            v_at, a_at = org_meta_map[oid]
            rows.append(
                {
                    "user_id": demo_user_id,
                    "organizer_id": oid,
                    "followed_at": _sample_followed_at(
                        user_created_at=user_created_map[demo_user_id],
                        org_verified_at=v_at,
                        org_applied_at=a_at,
                        now=now,
                        rng=rng,
                    ),
                }
            )

    user_ids = [u[0] for u in users]
    max_attempts = max(goal * 20, 1000)
    attempts = 0
    while len(rows) < goal and attempts < max_attempts:
        batch_size = min(goal - len(rows), 512)
        sampled_users = rng.choices(user_ids, k=batch_size)
        sampled_orgs = rng.choices(ranked_org_ids, weights=org_weights, k=batch_size)
        for uid, oid in zip(sampled_users, sampled_orgs, strict=True):
            attempts += 1
            if uid == oid or (uid, oid) in seen:
                continue
            seen.add((uid, oid))
            v_at, a_at = org_meta_map[oid]
            rows.append(
                {
                    "user_id": uid,
                    "organizer_id": oid,
                    "followed_at": _sample_followed_at(
                        user_created_at=user_created_map[uid],
                        org_verified_at=v_at,
                        org_applied_at=a_at,
                        now=now,
                        rng=rng,
                    ),
                }
            )
            if len(rows) >= goal:
                break

    if len(rows) < goal:
        remaining = [
            (uid, oid)
            for uid in user_ids
            for oid in ranked_org_ids
            if uid != oid and (uid, oid) not in seen
        ]
        rng.shuffle(remaining)
        for uid, oid in remaining[: goal - len(rows)]:
            seen.add((uid, oid))
            v_at, a_at = org_meta_map[oid]
            rows.append(
                {
                    "user_id": uid,
                    "organizer_id": oid,
                    "followed_at": _sample_followed_at(
                        user_created_at=user_created_map[uid],
                        org_verified_at=v_at,
                        org_applied_at=a_at,
                        now=now,
                        rng=rng,
                    ),
                }
            )

    return rows


def seed_follows(cur, fake, rng) -> None:
    cur.execute("SELECT count(*) FROM follow")
    if cur.fetchone()[0] > 0:
        print("       follow already populated, skipping")
        return

    cur.execute("SELECT user_id, email, created_at FROM users ORDER BY user_id")
    users = cur.fetchall()

    cur.execute(
        """
        SELECT
            op.organizer_id,
            u.email,
            op.verified_at,
            op.applied_at,
            COUNT(e.event_id) AS event_count
        FROM organizer_profile op
        JOIN users u ON u.user_id = op.organizer_id
        LEFT JOIN event e ON e.organizer_id = op.organizer_id
        WHERE op.status = 'verified'
        GROUP BY op.organizer_id, u.email, op.verified_at, op.applied_at
        ORDER BY op.organizer_id
        """
    )
    verified_orgs = cur.fetchall()

    missing = [
        name
        for name, data in [("users", users), ("verified organizer_profile", verified_orgs)]
        if not data
    ]
    if missing:
        print(f"       cannot seed follow yet, no rows in: {', '.join(missing)}")
        return

    rows = build_follows(rng, users, verified_orgs)
    if rows:
        cur.executemany(INSERT_SQL, rows)

    cur.execute(
        """
        SELECT
            count(*),
            count(*) FILTER (WHERE followed_at >= now() - INTERVAL '30 days')
        FROM follow
        """
    )
    total, recent_30d = cur.fetchone()
    print(f"       follow     {total:>5} rows ({recent_30d} in last 30 days)")


def main() -> None:
    fake = Faker("tr_TR")
    fake.seed_instance(STANDALONE_SEED)
    rng = random.Random(STANDALONE_SEED)
    with get_connection() as conn, conn.cursor() as cur:
        seed_follows(cur, fake, rng)


if __name__ == "__main__":
    main()
