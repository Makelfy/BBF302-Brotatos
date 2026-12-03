"""Populate the database with generated sample data.

Usage (from the repository root, after the tables exist):
    python -m seed                 # every seeder
    python -m seed users           # only the users table
    python -m seed users event     # only these tables (still run in FK order)

Each table has its own seeder module in this package, written by the member
responsible for that table. Seeders run in foreign-key order; a module that does
not exist yet is skipped, so members can add theirs independently.

Every seeder has the signature  seed_xxx(cur, fake, rng) -> None
and gets its own Faker / Random instance with a fixed seed, so the generated
data is reproducible and does not change when another seeder is added.
"""
import importlib
import importlib.util
import random
import sys

from faker import Faker

from db import get_connection

BASE_SEED = 302

# (module, function) in foreign-key dependency order.
SEEDERS = [
    ("seed.users", "seed_users"),                          # Bahadır Karadağ
    ("seed.organizer_profile", "seed_organizer_profiles"), # Ömer Faruk Demir
    ("seed.category", "seed_categories"),                  # Mehmet Furkan Unutan
    ("seed.venue", "seed_venues"),                         # Nagehan Raziye Dinç
    ("seed.event", "seed_events"),                         # Bahadır Karadağ
    ("seed.ticket_category", "seed_ticket_categories"),    # Nagehan Raziye Dinç
    ("seed.ticket_order", "seed_ticket_orders"),           # Muhammed Nusret Yavuz (tickets created with orders)
    ("seed.follow", "seed_follows"),                       # Ömer Faruk Demir
    ("seed.favorite", "seed_favorites"),                   # Mehmet Furkan Unutan
]


def main(only: list[str]) -> None:
    """Run all seeders, or only the tables named in `only` (e.g. ['users'])."""
    known = {module_name.removeprefix("seed.") for module_name, _ in SEEDERS}
    unknown = set(only) - known
    if unknown:
        raise SystemExit(f"Unknown table(s): {', '.join(sorted(unknown))}. Choose from: {', '.join(sorted(known))}")

    with get_connection() as conn:
        for index, (module_name, func_name) in enumerate(SEEDERS):
            if only and module_name.removeprefix("seed.") not in only:
                continue
            if importlib.util.find_spec(module_name) is None:
                print(f"[skip] {module_name} (not written yet)")
                continue

            seeder = getattr(importlib.import_module(module_name), func_name)
            fake = Faker("tr_TR")
            fake.seed_instance(BASE_SEED + index)
            rng = random.Random(BASE_SEED + index)

            print(f"[run ] {module_name}.{func_name}")
            with conn.cursor() as cur:
                seeder(cur, fake, rng)
            conn.commit()


if __name__ == "__main__":
    main(sys.argv[1:])
