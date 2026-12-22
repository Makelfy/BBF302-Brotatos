"""Seeder for the event table. Responsible member: Bahadır Karadağ.

Population plan (Milestone 2, section 7):
  - 500 rows, generated after organizer profiles, venues and categories
  - each event uses an existing verified organizer, venue and category
  - dates are spread over past and coming months; end is always after start
  - past events are 'completed'; future ones are mostly 'published',
    some 'draft' or 'cancelled'
  - every venue hosts several events (about 40 venues -> at least 3 each)
  - two events that are not cancelled never overlap at the same venue: the later one
    is moved by whole weeks, so it keeps its weekday and hour
"""
import re
from datetime import datetime, timedelta, timezone

TOTAL_EVENTS = 500
PAST_SHARE = 0.55
PAST_WINDOW_DAYS = 365
FUTURE_WINDOW_DAYS = 180
MIN_EVENTS_PER_VENUE = 3
DESCRIPTION_RATE = 0.85
FUTURE_STATUSES = ["published", "draft", "cancelled"]
FUTURE_STATUS_WEIGHTS = [0.75, 0.15, 0.10]

# Turkey is UTC+3 all year, so a fixed offset is enough (and works on Windows
# without the tzdata package).
ISTANBUL = timezone(timedelta(hours=3))

# Keys are category names normalised by _category_key(); unknown categories get weight 1.
CATEGORY_WEIGHTS = {
    "konser": 5, "tiyatro": 4, "standup": 3, "atölye": 3,
    "sergi": 2, "söyleşi": 2, "dans": 2, "festival": 1,
}
START_HOURS = {
    "atölye": [10, 11, 13, 14, 15],
    "sergi": [10, 11],
    "festival": [12, 14, 16],
    "söyleşi": [15, 18, 19],
}
DEFAULT_START_HOURS = [19, 20, 20, 21]

MUSIC_STYLES = ["Caz", "Akustik", "Rock", "Klasik Müzik", "Elektronik", "Türk Sanat Müziği", "Indie", "Blues"]
ADJECTIVES = ["Büyülü", "Unutulmaz", "Gece Yarısı", "Sonbahar", "Bahar", "Kış", "Yaz", "Modern", "Klasik", "Mavi"]
PLAYS = ["Martı", "Hamlet", "Vişne Bahçesi", "Bir Yaz Gecesi Rüyası", "Cimri", "Yaban Ördeği",
         "Godot'yu Beklerken", "Bernarda Alba'nın Evi", "Kel Şarkıcı", "Othello"]
STANDUP_TITLES = ["Pazartesi Sendromu", "Bir Gün Her Şey", "Trafikte Kaldım", "Ev Arkadaşı",
                  "Yeni Başlayanlar İçin Hayat", "Kira Günü", "Aile Toplantısı"]
CRAFTS = ["Seramik", "Ebru", "Suluboya", "Fotoğrafçılık", "Kaligrafi", "Ahşap Oyma",
          "İllüstrasyon", "Kahve Demleme", "Dijital Çizim", "Takı Tasarımı"]
LEVELS = ["Başlangıç", "Orta Seviye", "İleri Seviye", "Tanışma", "Ustalık Sınıfı"]
THEMES = ["Fotoğraf", "Dijital Sanat", "Heykel", "Çağdaş Resim", "İstanbul Manzaraları",
          "Grafik Tasarım", "Minyatür"]
TOPICS = ["Edebiyat", "Sinema", "Müzik", "Bilim", "Girişimcilik", "Şehir ve Mimari", "Yapay Zekâ", "Seyahat"]
DANCES = ["Tango", "Salsa", "Bachata", "Flamenko", "Çağdaş Dans", "Hip-Hop", "Bale", "Halk Dansları"]
SEASONS = ["Bahar", "Yaz", "Sonbahar", "Kış"]
DESCRIPTION_EXTRAS = [
    "Kapılar etkinlikten bir saat önce açılır.",
    "Sınırlı kontenjan, biletinizi erkenden alın.",
    "Mekân engelli erişimine uygundur.",
    "Etkinlik 18 yaş ve üzeri katılımcılar içindir.",
    "Etkinlik süresince fotoğraf çekimi serbesttir.",
    "Tüm malzemeler bilet fiyatına dahildir.",
]

INSERT_SQL = """
    INSERT INTO event (organizer_id, venue_id, category_id, title, description,
                       start_datetime, end_datetime, status, created_at)
    VALUES (%(organizer_id)s, %(venue_id)s, %(category_id)s, %(title)s, %(description)s,
            %(start_datetime)s, %(end_datetime)s, %(status)s, %(created_at)s)
"""


def _category_key(name: str) -> str:
    """'Stand-up' / 'Standup' -> 'standup', 'Atölye' -> 'atölye'."""
    return re.sub(r"[^a-zçğıöşü]", "", name.lower())


def _artist(fake) -> str:
    return f"{fake.first_name()} {fake.last_name()}"


def _title(key: str, category_name: str, fake, rng, district: str, year: int) -> str:
    if key == "konser":
        return rng.choice([
            f"{_artist(fake)} Konseri",
            f"{rng.choice(MUSIC_STYLES)} Gecesi: {_artist(fake)}",
            f"{rng.choice(ADJECTIVES)} {rng.choice(MUSIC_STYLES)} Akşamı",
        ])
    if key == "tiyatro":
        return rng.choice([rng.choice(PLAYS), f"{rng.choice(PLAYS)} ({fake.last_name()} Tiyatrosu)"])
    if key == "standup":
        return f"{_artist(fake)}: {rng.choice(STANDUP_TITLES)}"
    if key == "atölye":
        return f"{rng.choice(CRAFTS)} Atölyesi: {rng.choice(LEVELS)}"
    if key == "sergi":
        return rng.choice([f"{rng.choice(ADJECTIVES)} {rng.choice(THEMES)} Sergisi",
                           f"{_artist(fake)}: {rng.choice(THEMES)} Sergisi"])
    if key == "festival":
        return f"{district} {rng.choice(SEASONS)} Festivali {year}"
    if key == "söyleşi":
        return f"{_artist(fake)} ile {rng.choice(TOPICS)} Üzerine Söyleşi"
    if key == "dans":
        return rng.choice([f"{rng.choice(DANCES)} Gecesi", f"{rng.choice(ADJECTIVES)} {rng.choice(DANCES)} Gösterisi"])
    return f"{_artist(fake)} ile {category_name}"


def _duration(key: str, rng) -> timedelta:
    if key == "festival":
        return timedelta(days=rng.randint(1, 3), hours=rng.choice([6, 8, 10]))
    if key == "sergi":
        return timedelta(days=rng.randint(3, 30), hours=9)
    if key == "atölye":
        return timedelta(hours=rng.choice([2, 3, 4]))
    if key == "standup":
        return timedelta(minutes=rng.choice([75, 90, 105]))
    return timedelta(minutes=rng.choice([90, 120, 150, 180]))


def _random_between(rng, start: datetime, end: datetime) -> datetime:
    return start + timedelta(seconds=rng.uniform(0, (end - start).total_seconds()))


def overlaps(start, end, other_start, other_end) -> bool:
    """True if [start, end) and [other_start, other_end) share a moment. Like tstzrange,
    an event may start exactly when the previous one ends."""
    return start < other_end and other_start < end


def is_free(start, end, busy) -> bool:
    """True if [start, end) overlaps none of the (start, end) pairs in `busy`."""
    return not any(overlaps(start, end, s, e) for s, e in busy)


def weeks_to_free_slot(start, end, busy, *, step: int = 1, max_weeks: int = 520,
                       earliest=None, latest=None) -> int | None:
    """Smallest number of whole weeks that moves [start, end) to a free slot: 0 if it is
    free already, negative when `step` is -1. None if there is no free slot within
    `max_weeks`, or before the event would start before `earliest` or end after `latest`."""
    for weeks in range(max_weeks + 1):
        delta = timedelta(weeks=weeks * step)
        if (earliest and start + delta < earliest) or (latest and end + delta >= latest):
            return None
        if is_free(start + delta, end + delta, busy):
            return weeks * step
    return None


def separate_overlaps(rows: list[dict], ready_at: dict, now: datetime) -> None:
    """Move events (in place) until no two of them overlap at a venue; cancelled events do
    not occupy their venue. Uses no random numbers, so the other generated data is unchanged.

    Upcoming events move to a later week. Completed events move to a later week if they
    still end before `now`, otherwise to an earlier week after the organizer's verification
    (`ready_at`: organizer_id -> time)."""
    busy: dict[int, list[tuple]] = {}
    for row in sorted((r for r in rows if r["status"] != "cancelled"), key=lambda r: r["start_datetime"]):
        taken = busy.setdefault(row["venue_id"], [])
        start, end = row["start_datetime"], row["end_datetime"]
        ready = ready_at[row["organizer_id"]]

        if row["status"] == "completed":
            weeks = weeks_to_free_slot(start, end, taken, latest=now)
            if weeks is None:
                weeks = weeks_to_free_slot(start, end, taken, step=-1, earliest=ready + timedelta(days=7))
        else:
            weeks = weeks_to_free_slot(start, end, taken)
        if weeks is None:  # the venue has no free week left: this event did not take place
            row["status"] = "cancelled"
            continue

        if weeks:
            new_start, new_end = start + timedelta(weeks=weeks), end + timedelta(weeks=weeks)
            row["start_datetime"], row["end_datetime"] = new_start, new_end
            if weeks < 0:  # still created before it starts, and after the verification
                row["created_at"] = max(row["created_at"] + timedelta(weeks=weeks), ready + timedelta(hours=1))
            if row["title"].endswith(f" {start.year}"):  # festivals carry their year
                row["title"] = row["title"].removesuffix(str(start.year)) + str(new_start.year)
        taken.append((row["start_datetime"], row["end_datetime"]))


def _load_prerequisites(cur):
    cur.execute("""
        SELECT op.organizer_id, COALESCE(op.verified_at, op.applied_at)
        FROM organizer_profile op
        JOIN users u ON u.user_id = op.organizer_id
        WHERE op.status = 'verified' AND u.is_active
    """)
    organizers = cur.fetchall()
    cur.execute("SELECT venue_id, name, district FROM venue")
    venues = cur.fetchall()
    cur.execute("SELECT category_id, name FROM category")
    categories = cur.fetchall()
    return organizers, venues, categories


def build_events(fake, rng, organizers, venues, categories) -> list[dict]:
    now = datetime.now(ISTANBUL)

    # Popular organizers publish more events (long-tailed weights).
    organizer_weights = [rng.paretovariate(1.5) for _ in organizers]
    category_weights = [CATEGORY_WEIGHTS.get(_category_key(name), 1) for _, name in categories]

    # Every venue hosts at least MIN_EVENTS_PER_VENUE events; the rest are random.
    venue_plan = [v for v in venues for _ in range(MIN_EVENTS_PER_VENUE)][:TOTAL_EVENTS]
    venue_plan += rng.choices(venues, k=TOTAL_EVENTS - len(venue_plan))
    rng.shuffle(venue_plan)

    rows: list[dict] = []
    for venue_id, venue_name, district in venue_plan:
        organizer_id, organizer_ready_at = rng.choices(organizers, weights=organizer_weights)[0]
        category_id, category_name = rng.choices(categories, weights=category_weights)[0]
        key = _category_key(category_name)
        duration = _duration(key, rng)

        # An organizer can only have events after being verified.
        earliest_past = max(now - timedelta(days=PAST_WINDOW_DAYS), organizer_ready_at + timedelta(days=7))
        latest_past = now - duration - timedelta(days=1)
        is_past = rng.random() < PAST_SHARE and earliest_past < latest_past

        if is_past:
            start = _random_between(rng, earliest_past, latest_past)
            status = "completed"
        else:
            start = _random_between(rng, now + timedelta(days=1), now + timedelta(days=FUTURE_WINDOW_DAYS))
            status = rng.choices(FUTURE_STATUSES, weights=FUTURE_STATUS_WEIGHTS)[0]

        start = start.astimezone(ISTANBUL).replace(
            hour=rng.choice(START_HOURS.get(key, DEFAULT_START_HOURS)),
            minute=rng.choice([0, 30]), second=0, microsecond=0,
        )
        while is_past and start + duration >= now:  # a completed event has really ended
            start -= timedelta(days=1)
        end = start + duration

        # Created some weeks before it starts, after verification, never in the future.
        created_at = start - timedelta(days=rng.randint(14, 120), hours=rng.randint(0, 23))
        created_at = max(created_at, organizer_ready_at + timedelta(hours=1))
        created_at = min(created_at, now - timedelta(hours=rng.randint(1, 72)))
        # An organizer verified in the last days created it right after the verification.
        created_at = max(created_at, min(organizer_ready_at + timedelta(hours=1), now))

        description = None
        if rng.random() < DESCRIPTION_RATE:
            description = (f"{venue_name} ({district}) mekânında {category_name.lower()} etkinliği. "
                           f"{rng.choice(DESCRIPTION_EXTRAS)}")

        rows.append({
            "organizer_id": organizer_id,
            "venue_id": venue_id,
            "category_id": category_id,
            "title": _title(key, category_name, fake, rng, district, start.year)[:150],
            "description": description,
            "start_datetime": start,
            "end_datetime": end,
            "status": status,
            "created_at": created_at,
        })

    separate_overlaps(rows, dict(organizers), now)
    return rows


def seed_events(cur, fake, rng) -> None:
    cur.execute("SELECT count(*) FROM event")
    if cur.fetchone()[0] > 0:
        print("       event already populated, skipping")
        return

    organizers, venues, categories = _load_prerequisites(cur)
    missing = [name for name, rows in [("verified organizer_profile", organizers),
                                       ("venue", venues), ("category", categories)] if not rows]
    if missing:
        print(f"       cannot seed events yet, no rows in: {', '.join(missing)}")
        return

    cur.executemany(INSERT_SQL, build_events(fake, rng, organizers, venues, categories))

    cur.execute("SELECT status, count(*) FROM event GROUP BY status ORDER BY status")
    for status, total in cur.fetchall():
        print(f"       {status:<10} {total:>5} rows")
