"""Seeder for the organizer_profile table. Responsible member: Ömer Faruk Demir.

Population plan (Milestone 2, section 7):
  - ~60 rows total: one verified profile per organizer user (~50, verified by an
    admin), plus ~10 pending or suspended profiles from active regular users.
  - organizer_id always matches an existing user; leaves user@brotatos.test
    without a profile so it can demonstrate "Apply to become an organizer".
  - Matches the `seed/__main__.py` interface: `seed_organizer_profiles(cur, fake, rng)`.
"""

from __future__ import annotations

import random
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from faker import Faker

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import get_connection

STANDALONE_SEED = 303  # Matches BASE_SEED (302) + index 1 in seed/__main__.py
PENDING_COUNT = 7
SUSPENDED_COUNT = 3
DEMO_ORGANIZER_EMAIL = "organizer@brotatos.test"
DEMO_USER_EMAIL = "user@brotatos.test"

_TR_TO_ASCII = str.maketrans("çğıöşüÇĞİÖŞÜâîû", "cgiosuCGIOSUaiu")

_ORGANIZER_SUFFIXES = (
    "Sahne",
    "Kültür Sanat",
    "Prodüksiyon",
    "Müzik",
    "Etkinlik",
    "Atölye",
    "Kolektif",
    "Live",
    "Performans",
    "Stüdyo",
)

_ISTANBUL_DISTRICTS = (
    "Kadıköy",
    "Beşiktaş",
    "Beyoğlu",
    "Moda",
    "Karaköy",
    "Şişli",
    "Cihangir",
    "Üsküdar",
    "Bomonti",
    "Galata",
    "Nişantaşı",
    "Bakırköy",
    "Ataşehir",
    "Sarıyer",
    "Maslak",
)

_BIO_TEMPLATES = (
    "{district} merkezli bağımsız konser, tiyatro ve kültür-sanat organizasyonu.",
    "İstanbul genelinde canlı müzik, stand-up ve sahne performansları düzenleyen etkinlik ekibi.",
    "Yerel sanatçıları ve toplulukları bir araya getiren yaratıcı atölye ve söyleşi kolektifi.",
    "{district} ve çevresinde festival, sergi ve disiplinlerarası sanat etkinlikleri üretir.",
    "Akustik konserler, bağımsız tiyatro oyunları ve hafta sonu atölyeleri için organizasyon platformu.",
)

INSERT_SQL = """
    INSERT INTO organizer_profile (
        organizer_id,
        display_name,
        bio,
        contact_email,
        website,
        status,
        applied_at,
        verified_at,
        verified_by
    )
    VALUES (
        %(organizer_id)s,
        %(display_name)s,
        %(bio)s,
        %(contact_email)s,
        %(website)s,
        %(status)s,
        %(applied_at)s,
        %(verified_at)s,
        %(verified_by)s
    )
    ON CONFLICT (organizer_id) DO NOTHING
"""


def _slugify(text: str) -> str:
    ascii_text = text.translate(_TR_TO_ASCII).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug or "organizer"


def _build_profile_fields(
    *,
    email: str,
    full_name: str,
    fake: Faker,
    rng: random.Random,
    used_names: set[str],
    index: int,
) -> tuple[str, str | None, str | None, str | None]:
    if email == DEMO_ORGANIZER_EMAIL:
        return (
            "Brotatos Live Events",
            "İstanbul merkezli konser, tiyatro ve atölye organizatörü (demo hesabı).",
            "events@brotatos.test",
            "https://brotatos.test",
        )

    district = rng.choice(_ISTANBUL_DISTRICTS)
    suffix = rng.choice(_ORGANIZER_SUFFIXES)

    display_name = ""
    for attempt in range(20):
        if attempt % 3 == 0:
            candidate = f"{district} {suffix}"
        elif attempt % 3 == 1:
            base = fake.last_name() if attempt < 10 else full_name.split()[0]
            candidate = f"{base} {suffix}"
        else:
            company_word = fake.company().split()[0].strip(",.")
            candidate = f"{company_word} {suffix}"
        candidate = candidate.strip()[:100]
        if candidate and candidate not in used_names:
            display_name = candidate
            break

    if not display_name:
        display_name = f"{district} {suffix} {index}"[:100]
    used_names.add(display_name)

    slug = f"{_slugify(display_name)[:40]}-{index}"
    bio = None if rng.random() < 0.10 else rng.choice(_BIO_TEMPLATES).format(district=district)
    contact_email = None if rng.random() < 0.05 else f"info@{slug}.com.tr"
    website = None if rng.random() < 0.15 else f"https://{slug}.com.tr"
    return display_name, bio, contact_email, website


def _clamp_timestamp(ts: datetime, lower: datetime, upper: datetime) -> datetime:
    if ts < lower:
        return lower
    if ts > upper:
        return upper
    return ts


def build_organizer_profiles(
    fake: Faker,
    rng: random.Random,
    users: list[tuple],
    *,
    pending_count: int = PENDING_COUNT,
    suspended_count: int = SUSPENDED_COUNT,
) -> list[dict]:
    now = datetime.now(timezone.utc)
    admins = [u for u in users if u[3] == "admin"]
    organizer_users = [u for u in users if u[3] == "organizer"]
    regular_candidates = [
        u
        for u in users
        if u[3] == "user" and u[4] is True and u[1] != DEMO_USER_EMAIL
    ]

    used_names: set[str] = set()
    rows: list[dict] = []
    seq = 1

    # 1. One verified profile per organizer user.
    for user_id, email, full_name, _role, _is_active, created_at in organizer_users:
        display_name, bio, contact_email, website = _build_profile_fields(
            email=email,
            full_name=full_name,
            fake=fake,
            rng=rng,
            used_names=used_names,
            index=seq,
        )
        seq += 1

        lower = min(created_at, now)
        applied_at = _clamp_timestamp(
            lower + timedelta(hours=rng.randint(1, 72)),
            lower,
            now,
        )
        verified_at = _clamp_timestamp(
            applied_at + timedelta(hours=rng.randint(2, 168)),
            applied_at,
            now,
        )
        verified_by = rng.choice(admins)[0] if admins else None

        rows.append(
            {
                "organizer_id": user_id,
                "display_name": display_name,
                "bio": bio,
                "contact_email": contact_email,
                "website": website,
                "status": "verified",
                "applied_at": applied_at,
                "verified_at": verified_at,
                "verified_by": verified_by,
            }
        )

    # 2. Additional pending and suspended profiles from active regular users.
    rng.shuffle(regular_candidates)
    extra_total = min(len(regular_candidates), pending_count + suspended_count)
    actual_pending = min(pending_count, extra_total)

    for idx, user in enumerate(regular_candidates[:extra_total]):
        user_id, email, full_name, _role, _is_active, created_at = user
        display_name, bio, contact_email, website = _build_profile_fields(
            email=email,
            full_name=full_name,
            fake=fake,
            rng=rng,
            used_names=used_names,
            index=seq,
        )
        seq += 1

        lower = min(created_at, now)
        if idx < actual_pending:
            status = "pending"
            recent_floor = max(lower, now - timedelta(days=30))
            span_seconds = max(0, int((now - recent_floor).total_seconds()))
            applied_at = recent_floor + timedelta(
                seconds=rng.randint(0, span_seconds) if span_seconds else 0
            )
            verified_at = None
            verified_by = None
        else:
            status = "suspended"
            applied_at = _clamp_timestamp(
                lower + timedelta(hours=rng.randint(1, 72)),
                lower,
                now,
            )
            verified_at = _clamp_timestamp(
                applied_at + timedelta(hours=rng.randint(2, 168)),
                applied_at,
                now,
            )
            verified_by = rng.choice(admins)[0] if admins else None

        rows.append(
            {
                "organizer_id": user_id,
                "display_name": display_name,
                "bio": bio,
                "contact_email": contact_email,
                "website": website,
                "status": status,
                "applied_at": applied_at,
                "verified_at": verified_at,
                "verified_by": verified_by,
            }
        )

    return rows


def seed_organizer_profiles(cur, fake, rng) -> None:
    cur.execute("SELECT count(*) FROM organizer_profile")
    if cur.fetchone()[0] > 0:
        print("       organizer_profile already populated, skipping")
        return

    cur.execute(
        """
        SELECT user_id, email, full_name, role, is_active, created_at
        FROM users
        ORDER BY user_id
        """
    )
    users = cur.fetchall()
    if not users:
        print("       cannot seed organizer_profile yet, no rows in: users")
        return

    rows = build_organizer_profiles(fake, rng, users)
    if rows:
        cur.executemany(INSERT_SQL, rows)

    cur.execute(
        "SELECT status, count(*) FROM organizer_profile GROUP BY status ORDER BY status"
    )
    for status, total in cur.fetchall():
        print(f"       {status:<10} {total:>5} rows")


def main() -> None:
    fake = Faker("tr_TR")
    fake.seed_instance(STANDALONE_SEED)
    rng = random.Random(STANDALONE_SEED)
    with get_connection() as conn, conn.cursor() as cur:
        seed_organizer_profiles(cur, fake, rng)


if __name__ == "__main__":
    main()
