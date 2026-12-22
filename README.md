# Brotatos

**Brotatos** is a web site for finding events, buying tickets and selling them as an organizer.

[![CI](https://github.com/Makelfy/BBF302-Brotatos/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Makelfy/BBF302-Brotatos/actions/workflows/ci.yml)
[![Coverage: 96%](https://img.shields.io/badge/coverage-96%25-brightgreen)](#tests-and-coverage)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776AB?logo=python&logoColor=white)
![Flask 3](https://img.shields.io/badge/flask-3-000000?logo=flask&logoColor=white)
![PostgreSQL 15+](https://img.shields.io/badge/postgresql-15%2B-4169E1?logo=postgresql&logoColor=white)
![Raw SQL, no ORM](https://img.shields.io/badge/raw%20SQL-no%20ORM-0B3027)

Term project of **Team Brotatos** for BBF 302E Database Systems (Fall 2026).
The pages are in Turkish. The code and the documents are mostly in English.

## Screenshots

All events, people and sales in the pictures are generated sample data.

| Home page | Event page with ticket selection |
| --- | --- |
| ![Home page](docs/screenshots/home.png) | ![Event page](docs/screenshots/event.png) |

| Sales dashboard of an organizer | Events on a phone |
| --- | --- |
| ![Sales dashboard](docs/screenshots/sales-dashboard.png) | <img src="docs/screenshots/events-phone.png" alt="Event list on a phone" width="260"> |

## Features

**Visitor (no account)**
- Browse upcoming events and organizer pages, and see the most followed organizers
- Search events that still have tickets by word, category, city, district, date and price
- See "people who bought this also bought" suggestions on event pages

**User**
- Buy up to 10 tickets per event, pay within 15 minutes, get a refund before the event starts, rename a ticket
- Save favorite events with a note, follow organizers, get a personal event feed
- Apply to become an organizer

Payment is only simulated: no real payment service is connected.

**Organizer (after an admin approves the application)**
- Create, edit, publish, cancel and delete events, venues and ticket categories
- See the attendee list and check tickets in at the door
- Follow sales, reserved seats, revenue, occupancy and daily sales on the sales pages

**Admin**
- Approve, reject or suspend organizers, delete a profile without events
- Manage users: search, change role, activate, deactivate, delete
- Manage categories and see category statistics
- Manage the events, venues and ticket categories of every organizer

## Architecture

```text
Browser -> routes/ (Flask pages, role and CSRF checks) -> crud/ (raw SQL) -> PostgreSQL
                 \-> templates/ + static/ (HTML, CSS, JavaScript)
```

- The SQL is written by hand and run with psycopg 3. Values are always sent as query parameters.
- 10 tables. Rules are kept in the database: primary, foreign, unique and check constraints,
  one exclusion constraint (no two published events at one venue at the same time) and the triggers in
  [sql/rules.sql](sql/rules.sql) for rules between tables.
- 10 complex queries, Q-01 to Q-10. The [team table](#team) shows who wrote which one.
- Buying tickets is one transaction with a row lock, so a ticket quota cannot be oversold.
- Passwords are stored as hashes. Every POST form has a CSRF token.

![ER diagram in Chen notation](chen-er-diagram.png)

Tables, columns and rules in detail: [er-diagram.md](er-diagram.md).

## Quick start

You need **Python 3.13+**, **PostgreSQL 15+** and [uv](https://docs.astral.sh/uv/) (or pip).

**1. Get the code**

```bash
git clone https://github.com/Makelfy/BBF302-Brotatos.git
cd BBF302-Brotatos
```

**2. Install the packages**

```bash
uv sync
```

Or, the simple way with pip:

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If you use pip, leave out `uv run` in the commands below.

**3. Create an empty database and the settings file**

```bash
createdb brotatos
cp .env.example .env
uv run python -c "import secrets; print(secrets.token_hex(32))"
```

Open `.env`. Put your database address in `DATABASE_URL` and the printed key in `FLASK_SECRET_KEY`.
Never commit this file.

**4. Create the tables, add sample data and start the site**

```bash
uv run python db.py          # 10 tables with constraints and indexes, safe to run again
uv run python -m seed        # sample data, skips tables that already have rows
uv run python app.py
```

Open <http://127.0.0.1:5000>. For automatic reload while coding, set `FLASK_DEBUG=1` in `.env`.
The tables can also be created with `psql -d brotatos -f sql/init.sql`.

An older database may have published events that overlap at one venue. Then `db.py` stops; move them with
`uv run python -m seed.fix_overlaps --apply` and run `db.py` again (without `--apply` it only lists them).

The sample data has 1,000 users, 500 events, 3,000 orders and more than 6,000 tickets.
It is made with a fixed random seed (302).

### Demo accounts

The sample data has three demo accounts. The password of all three is **`Brotatos123!`**

| Role | E-mail | Try this |
| --- | --- | --- |
| `admin` | `admin@brotatos.test` | Approve organizers, manage users and categories |
| `organizer` | `organizer@brotatos.test` | Manage events, see sales, check tickets in |
| `user` | `user@brotatos.test` | Buy tickets, save favorites, open the personal feed |

## Tests and coverage

> **Never run the tests on the shared database.** They insert and delete rows.
> They need a **local** database with the sample data, and they refuse any other host.

```bash
uv run pytest --cov
```

With pip, first run `pip install pytest pytest-cov`.

The run fails if the total coverage is below **80%**. The same tests run in
[GitHub Actions](.github/workflows/ci.yml) for every pull request, on a new PostgreSQL 17 database.

Result on 22 December 2026: **372 tests passed, 96% coverage** (lines and branches).

| Module | Coverage | Module | Coverage |
| --- | ---: | --- | ---: |
| `app.py` | 93% | `routes/_auth.py` | 100% |
| `db.py` | 68% | `routes/_csrf.py` | 100% |
| `crud/admin_users.py` | 97% | `routes/admin_users.py` | 96% |
| `crud/attendee.py` | 97% | `routes/categories.py` | 93% |
| `crud/category.py` | 100% | `routes/events.py` | 97% |
| `crud/event.py` | 100% | `routes/favorites.py` | 100% |
| `crud/favorite.py` | 95% | `routes/orders.py` | 100% |
| `crud/follow.py` | 96% | `routes/organizers.py` | 98% |
| `crud/organizer_profile.py` | 98% | `routes/tickets.py` | 93% |
| `crud/ticket_category.py` | 93% | `routes/users.py` | 95% |
| `crud/ticket_order.py` | 99% | `routes/venues.py` | 93% |
| `crud/users.py` | 100% | `routes/_input.py` | 100% |
| `crud/venue.py` | 97% | `routes/_redirect.py` | 100% |
| | | **Total** | **96%** |

What is tested:

- the main flows from page to database: register, buy, pay, refund, check in, create an event
- who may open and change what, for each role, and suspended organizers
- the business rules: ticket quota, venue capacity, sales dates, one check-in per ticket
- the database rules with plain SQL, without the application
- transactions: a failed purchase leaves nothing behind, two people acting at the same time
- SQL injection text in every query parameter and form field
- search filters, CSRF tokens, form labels and other accessibility markup

## Project structure

```text
app.py                  Flask application, error pages, security headers
db.py                   database connection, creates the tables
crud/                   all main queries, one file per topic (Q-01 to Q-10 are here)
routes/                 pages and forms, one Flask blueprint per topic
templates/              Jinja2 templates, all pages share base.html
static/                 CSS, JavaScript and pictures
sql/init.sql            creates all tables with psql
sql/tables/             one SQL file per table
sql/rules.sql           triggers for the rules between tables
seed/                   sample data generator, one file per table
tests/                  pytest tests
perf/                   speed measurement with 10 times the data
docs/                   test evidence and screenshots
pyproject.toml, uv.lock packages and test settings
requirements.txt        runtime packages for pip
.env.example            template for the settings file
.github/                CI workflow and pull request template
```

## Documentation

- [er-diagram.md](er-diagram.md): data model, both ER diagrams, rules of each table
- [docs/NFR_EVIDENCE.md](docs/NFR_EVIDENCE.md): test coverage, accessibility and Lighthouse results
- [perf/README.md](perf/README.md): how query speed is measured with 10 times the data
- [CONTRIBUTING.md](CONTRIBUTING.md): how the team works on this repository
- [CHANGELOG.md](CHANGELOG.md): what changed in each milestone

## Team

| Member | GitHub | Tables | Complex queries |
| --- | --- | --- | --- |
| **Bahadır Karadağ** (leader) | `Makelfy` | `users`, `event` | Q-01 Personalized feed, Q-02 Co-purchase recommendations |
| **Ömer Faruk Demir** | `omerfaruk-demir` | `organizer_profile`, `follow` | Q-05 Organizer public stats, Q-09 Most-followed organizers |
| **Muhammed Nusret Yavuz** | `mn-yvz` | `ticket_order`, `ticket` | Q-07 My orders, Q-08 Events with tickets left |
| **Nagehan Raziye Dinç** | `crazysnailooo` | `venue`, `ticket_category` | Q-04 Attendee list and check-in, Q-06 Sales dashboard |
| **Mehmet Furkan Unutan** | `itu-itis-unutan23` | `category`, `favorite` | Q-03 Category usage stats, Q-10 Favorite-to-purchase conversion |
