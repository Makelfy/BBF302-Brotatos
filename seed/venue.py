"""Seeder for the venue table. Responsible member: Nagehan Raziye Dinç.

Population plan (Milestone 2, section 7):
  - 40 venues: a hand-written list of real Istanbul venue names (the last two
    are made-up small rooms for workshops and talks); addresses and capacities
    are realistic sample values
  - capacities go from small stages (about 40-150) to big halls (5000)
  - created_by is an existing active admin or organizer; each venue is created
    after its creator's account and long before the events that use it
  - runs before the event seeder, so every event can pick an existing venue
"""
from datetime import datetime, timedelta, timezone

# Venues must exist before the oldest generated event (events reach back about
# 365 + 120 days), so only accounts older than this can be the creator.
MIN_CREATOR_AGE_DAYS = 500

# (name, address, district, capacity). All venues are in Istanbul.
VENUES = [
    ("Zorlu PSM",                                "Levazım Mah. Koru Sok. No:2",             "Beşiktaş",    2200),
    ("Volkswagen Arena",                         "Huzur Mah. Maslak Ayazağa Cad.",           "Sarıyer",     5000),
    ("Harbiye Cemil Topuzlu Açıkhava Tiyatrosu", "Harbiye Mah. Taşkışla Cad.",               "Şişli",       4000),
    ("Atatürk Kültür Merkezi",                   "Gümüşsuyu Mah. Taksim Meydanı",            "Beyoğlu",     2000),
    ("Bostancı Gösteri Merkezi",                 "İçerenköy Mah. Bostancı",                  "Kadıköy",     3000),
    ("Babylon Bomonti",                          "Cumhuriyet Mah. Tarihi Bira Fabrikası",    "Şişli",        800),
    ("IF Performance Hall Beşiktaş",             "Sinanpaşa Mah. Ortabahçe Cad.",            "Beşiktaş",     700),
    ("Salon İKSV",                               "Şişhane Mah. Sadi Konuralp Cad.",          "Beyoğlu",      600),
    ("KüçükÇiftlik Park",                        "Harbiye Mah. Kadırgalar Cad.",             "Şişli",       4500),
    ("Maximum Uniq Hall",                        "Huzur Mah. Maslak Ayazağa Cad.",           "Sarıyer",     1500),
    ("Cemal Reşit Rey Konser Salonu",            "Harbiye Mah. Darülbedai Cad.",             "Şişli",        860),
    ("Caddebostan Kültür Merkezi",               "Caddebostan Mah. Haldun Taner Sok.",       "Kadıköy",      950),
    ("Süreyya Operası",                          "Caferağa Mah. Bahariye Cad.",              "Kadıköy",      550),
    ("Moda Sahnesi",                             "Caferağa Mah. Bahariye Cad.",              "Kadıköy",      300),
    ("DasDas",                                   "Atatürk Mah. Ataşehir Bulvarı",            "Ataşehir",     900),
    ("Akbank Sanat",                             "Tomtom Mah. İstiklal Cad.",                "Beyoğlu",      200),
    ("Borusan Müzik Evi",                        "Asmalımescit Mah. İstiklal Cad.",          "Beyoğlu",      150),
    ("Nardis Jazz Club",                         "Bereketzade Mah. Galata Kulesi Sok.",      "Beyoğlu",      120),
    ("Salt Galata",                              "Arap Cami Mah. Bankalar Cad.",             "Beyoğlu",      250),
    ("Pera Müzesi",                              "Tepebaşı Mah. Meşrutiyet Cad.",            "Beyoğlu",      180),
    ("İstanbul Modern",                          "Kılıçali Paşa Mah. Tophane İskele Cad.",   "Beyoğlu",      350),
    ("Arter",                                    "Kalyoncu Kulluğu Mah. Irmak Cad.",         "Beyoğlu",      300),
    ("Lütfi Kırdar Kongre Merkezi",              "Harbiye Mah. Darülbedai Cad.",             "Şişli",       2000),
    ("Haliç Kongre Merkezi",                     "Sütlüce Mah. Karaağaç Cad.",               "Beyoğlu",     3000),
    ("Sinan Erdem Spor Salonu",                  "Yeşilyurt Mah. Dr. Sadık Ahmet Cad.",      "Bakırköy",    5000),
    ("Bomontiada",                               "Merkez Mah. Birahane Sok.",                "Şişli",       1000),
    ("Fişekhane",                                "Kazlıçeşme Mah. Kennedy Cad.",             "Zeytinburnu", 1200),
    ("Life Park",                                "Zekeriyaköy Mah. Ayazağa Cad.",            "Sarıyer",     5000),
    ("Parkorman",                                "Emirgan Mah. Fatih Sultan Mehmet Köprüsü", "Sarıyer",     5000),
    ("Maltepe Sahil Etkinlik Alanı",             "Cevizli Mah. Sahil Yolu",                  "Maltepe",     5000),
    ("Akatlar Kültür Merkezi",                   "Akat Mah. Zeytinoğlu Cad.",                "Beşiktaş",     600),
    ("Ortaköy Kültür Merkezi",                   "Ortaköy Mah. Muvakkithane Cad.",           "Beşiktaş",     400),
    ("Üsküdar Stüdyo Sahnesi",                   "Mimar Sinan Mah. Hakimiyeti Milliye Cad.", "Üsküdar",      250),
    ("Tiyatro Pera",                             "Asmalımescit Mah. Sofyalı Sok.",           "Beyoğlu",      200),
    ("Kumbaracı50",                              "Kılıçali Paşa Mah. Kumbaracı Yokuşu",      "Beyoğlu",      100),
    ("Trump Sahne",                              "Kuştepe Mah. Mecidiyeköy Yolu Cad.",       "Şişli",       1200),
    ("Uniq Açıkhava",                            "Huzur Mah. Maslak Ayazağa Cad.",           "Sarıyer",     3500),
    ("Beşiktaş Kültür Merkezi",                  "Sinanpaşa Mah. Ihlamurdere Cad.",          "Beşiktaş",     500),
    ("Kadıköy Atölye Stüdyo",                    "Osmanağa Mah. Moda Cad.",                  "Kadıköy",       40),
    ("Galata Söyleşi Salonu",                    "Müeyyetzade Mah. Galata Kulesi Sok.",      "Beyoğlu",       80),
]
CITY = "İstanbul"

INSERT_SQL = """
    INSERT INTO venue (created_by, name, address, district, city, capacity, created_at)
    VALUES (%(created_by)s, %(name)s, %(address)s, %(district)s, %(city)s, %(capacity)s, %(created_at)s)
    ON CONFLICT (name, city) DO NOTHING
"""


def _load_creators(cur) -> list[tuple[int, datetime]]:
    """Active admins and organizers that are old enough to have added a venue.
    If there are none (e.g. a tiny test database), any active admin/organizer is used."""
    cur.execute("""
        SELECT user_id, created_at
        FROM users
        WHERE role IN ('admin', 'organizer') AND is_active
        ORDER BY user_id
    """)
    rows = cur.fetchall()
    cutoff = datetime.now(timezone.utc) - timedelta(days=MIN_CREATOR_AGE_DAYS)
    old_enough = [row for row in rows if row[1] <= cutoff]
    return old_enough or rows


def build_venues(rng, creators) -> list[dict]:
    now = datetime.now(timezone.utc)
    rows: list[dict] = []
    for name, address, district, capacity in VENUES:
        created_by, creator_since = rng.choice(creators) if creators else (None, None)
        if creator_since is not None:
            # Added within the first two months of the creator's account, never in the future.
            created_at = creator_since + timedelta(days=rng.randint(1, 60), hours=rng.randint(0, 23))
            created_at = min(created_at, now - timedelta(days=1))
        else:
            created_at = now - timedelta(days=rng.randint(500, 700))
        rows.append({
            "created_by": created_by,
            "name": name,
            "address": address,
            "district": district,
            "city": CITY,
            "capacity": capacity,
            "created_at": created_at,
        })
    return rows


def seed_venues(cur, fake, rng) -> None:
    cur.execute("SELECT count(*) FROM venue")
    if cur.fetchone()[0] > 0:
        print("       venue already populated, skipping")
        return

    creators = _load_creators(cur)
    if not creators:
        print("       no admin/organizer users yet, venues get created_by = NULL")

    cur.executemany(INSERT_SQL, build_venues(rng, creators))

    cur.execute("""
        SELECT count(*), count(created_by), min(capacity), max(capacity), count(DISTINCT district)
        FROM venue
    """)
    total, with_creator, min_cap, max_cap, districts = cur.fetchone()
    print(f"       {total} venues in {districts} districts, capacity {min_cap}-{max_cap}, "
          f"{with_creator} with a creator")
