"""Seeder for the users table. Responsible member: Bahadır Karadağ.

Population plan (Milestone 2, section 7):
  - 1000 rows generated with Faker (tr_TR locale)
  - 3 admins, about 50 organizers, the rest regular users
  - about 3% of the accounts are inactive
  - e-mails are unique and lower-case; only salted password hashes are stored
  - fixed demo accounts admin@, organizer@ and user@brotatos.test for testing

Every generated account uses the password SEED_PASSWORD so any of them can log in.
"""
import re
from datetime import datetime, timedelta, timezone

from werkzeug.security import generate_password_hash

TOTAL_USERS = 1000
ADMIN_COUNT = 3
ORGANIZER_COUNT = 50
INACTIVE_RATE = 0.03
PHONE_RATE = 0.70

SEED_PASSWORD = "Brotatos123!"
# Salted PBKDF2 with fewer iterations than the app default, so hashing 1000
# accounts takes seconds instead of minutes. check_password_hash() reads the
# method from the stored hash, so login works the same way.
SEED_HASH_METHOD = "pbkdf2:sha256:20000"

# (email, full_name, role). They count toward the totals above.
DEMO_ACCOUNTS = [
    ("admin@brotatos.test", "Brotatos Admin", "admin"),
    ("organizer@brotatos.test", "Brotatos Organizatör", "organizer"),
    ("user@brotatos.test", "Brotatos Kullanıcı", "user"),
]

# Turkish mobile operator prefixes (5xx).
MOBILE_PREFIXES = ["30", "32", "33", "35", "36", "38", "42", "43", "44", "45", "52", "53", "54", "55"]

_TR_TO_ASCII = str.maketrans("çğıöşüÇĞİÖŞÜâîû", "cgiosuCGIOSUaiu")

INSERT_SQL = """
    INSERT INTO users (email, password_hash, full_name, phone, role, is_active, created_at)
    VALUES (%(email)s, %(password_hash)s, %(full_name)s, %(phone)s, %(role)s, %(is_active)s, %(created_at)s)
    ON CONFLICT (email) DO NOTHING
"""


def _email_local_part(first_name: str, last_name: str) -> str:
    """'Ayşe Nur', 'Çelik' -> 'aysenur.celik' (translate before lower() so 'İ' maps cleanly)."""
    raw = f"{first_name}.{last_name}".translate(_TR_TO_ASCII).lower()
    return re.sub(r"[^a-z0-9.]", "", raw)


def _unique_email(fake, rng, first_name: str, last_name: str, used: set[str]) -> str:
    local = _email_local_part(first_name, last_name)
    domain = fake.free_email_domain()
    email = f"{local}@{domain}"
    while email in used:
        email = f"{local}{rng.randint(1, 999)}@{domain}"
    used.add(email)
    return email


def _phone(rng) -> str:
    return f"+905{rng.choice(MOBILE_PREFIXES)}{rng.randint(0, 9_999_999):07d}"


def build_users(fake, rng) -> list[dict]:
    now = datetime.now(timezone.utc)

    # Roles for the generated (non-demo) accounts.
    demo_roles = [role for _, _, role in DEMO_ACCOUNTS]
    admins = ADMIN_COUNT - demo_roles.count("admin")
    organizers = ORGANIZER_COUNT - demo_roles.count("organizer")
    regulars = TOTAL_USERS - len(DEMO_ACCOUNTS) - admins - organizers
    roles = ["admin"] * admins + ["organizer"] * organizers + ["user"] * regulars
    rng.shuffle(roles)

    # Only regular users are deactivated; demo, admin and organizer accounts stay active.
    regular_positions = [i for i, role in enumerate(roles) if role == "user"]
    inactive_positions = set(rng.sample(regular_positions, round(TOTAL_USERS * INACTIVE_RATE)))

    used_emails = {email for email, _, _ in DEMO_ACCOUNTS}
    rows: list[dict] = []

    for email, full_name, role in DEMO_ACCOUNTS:
        rows.append({
            "email": email,
            "password_hash": generate_password_hash(SEED_PASSWORD, method=SEED_HASH_METHOD),
            "full_name": full_name,
            "phone": None,
            "role": role,
            "is_active": True,
            "created_at": now - timedelta(days=730),
        })

    for position, role in enumerate(roles):
        first_name, last_name = fake.first_name(), fake.last_name()

        if role == "admin":
            # Admins are among the first accounts on the platform.
            created_at = now - timedelta(days=rng.randint(700, 729), hours=rng.randint(0, 23))
        else:
            created_at = fake.date_time_between(start_date="-2y", end_date="-1d", tzinfo=timezone.utc)

        rows.append({
            "email": _unique_email(fake, rng, first_name, last_name, used_emails),
            "password_hash": generate_password_hash(SEED_PASSWORD, method=SEED_HASH_METHOD),
            "full_name": f"{first_name} {last_name}",
            "phone": _phone(rng) if rng.random() < PHONE_RATE else None,
            "role": role,
            "is_active": position not in inactive_positions,
            "created_at": created_at,
        })

    return rows


def seed_users(cur, fake, rng) -> None:
    cur.execute("SELECT count(*) FROM users")
    if cur.fetchone()[0] > 0:
        print("       users already populated, skipping")
        return

    rows = build_users(fake, rng)
    cur.executemany(INSERT_SQL, rows)

    cur.execute("""
        SELECT role, count(*), count(*) FILTER (WHERE NOT is_active)
        FROM users GROUP BY role ORDER BY role
    """)
    for role, total, inactive in cur.fetchall():
        print(f"       {role:<10} {total:>5} rows ({inactive} inactive)")
