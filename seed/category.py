"""Seeder for the category table. Responsible member: Mehmet Furkan Unutan.

Population plan (Milestone 2, section 7):
  - 8 rows from a hand-written list, inserted with raw SQL
  - Konser, Tiyatro, Stand-up, Atölye, Sergi, Festival, Söyleşi, Dans
  - every generated event references one of them (seed/event.py weights these names)

Lookup data: the list does not change with the random seed.
"""

CATEGORIES = [
    ("Konser", "Canlı müzik performansları: solo sanatçılar, gruplar ve orkestralar."),
    ("Tiyatro", "Sahne oyunları, müzikaller ve tek kişilik gösteriler."),
    ("Stand-up", "Tek kişilik komedi gösterileri."),
    ("Atölye", "Uygulamalı eğitim ve workshop etkinlikleri."),
    ("Sergi", "Sanat, fotoğraf ve tasarım sergileri."),
    ("Festival", "Çok günlü veya çok sahneli etkinlikler."),
    ("Söyleşi", "Konuşma, panel ve imza günleri."),
    ("Dans", "Dans gösterileri ve sosyal dans geceleri."),
]

# The unique index on lower(name) (Turkish ICU collation) also catches "konser" vs "Konser".
INSERT_SQL = """
    INSERT INTO category (name, description)
    VALUES (%(name)s, %(description)s)
    ON CONFLICT DO NOTHING
"""


def seed_categories(cur, fake, rng) -> None:
    cur.execute("SELECT count(*) FROM category")
    if cur.fetchone()[0] > 0:
        print("       category already populated, skipping")
        return

    cur.executemany(INSERT_SQL, [{"name": name, "description": description}
                                 for name, description in CATEGORIES])

    cur.execute("SELECT count(*) FROM category")
    print(f"       category   {cur.fetchone()[0]:>5} rows")
