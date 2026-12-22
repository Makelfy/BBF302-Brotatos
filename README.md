# BBF302-Brotatos — Local Event Discovery & Ticketing Platform

BBF 302E Database Systems term project (Fall 2026) by **Team Brotatos**.
Built with **Python**, **Flask**, and **PostgreSQL** (`psycopg3`) using **100% raw parameterized SQL** (no ORM, no SQLite).

## Team Members & Responsibilities

| Member | GitHub | Tables | Complex Queries |
| --- | --- | --- | --- |
| **Bahadır Karadağ** (Leader) | `Makelfy` | `users`, `event` | Q-01 (Personalized Feed), Q-02 (Co-Purchase Recommendations) |
| **Ömer Faruk Demir** | `omerfaruk-demir` | `organizer_profile`, `follow` | Q-05 (Organizer Public Stats), Q-09 (Most-Followed Organizers) |
| **Muhammed Nusret Yavuz** | `mn-yvz` | `ticket_order`, `ticket` | Q-07 (My Orders), Q-08 (Events With Tickets Left) |
| **Nagehan Raziye Dinç** | `crazysnailooo` | `venue`, `ticket_category` | Q-04 (Attendee List & Check-in), Q-06 (Sales Dashboard) |
| **Mehmet Furkan Unutan** | `itu-itis-unutan23` | `category`, `favorite` | Q-03 (Category Usage Stats), Q-10 (Favorite-to-Purchase Conversion) |

## Prerequisites

- **Python 3.13+** (tested on Python 3.13 and 3.14)
- **PostgreSQL 15+** (local instance or hosted PostgreSQL such as Neon)
- [`uv`](https://docs.astral.sh/uv/) (recommended) or `pip`

## Quick Start (from a fresh clone)

1. **Clone the repository**

   ```bash
   git clone https://github.com/Makelfy/BBF302-Brotatos.git
   cd BBF302-Brotatos
   ```

2. **Install dependencies**

   Using `uv`:

   ```bash
   uv sync
   ```

   Or using `pip` inside a virtual environment:

   ```bash
   python -m venv .venv
   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
   # macOS / Linux:      source .venv/bin/activate
   pip install -e .
   ```

3. **Configure environment variables**

   Copy `.env.example` to `.env` and fill in `DATABASE_URL` and `FLASK_SECRET_KEY`:

   ```bash
   cp .env.example .env
   ```

   Generate a random secret key for `FLASK_SECRET_KEY`:

   ```bash
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

4. **Create the database schema (all 10 tables, constraints, and indexes)**

   ```bash
   python db.py
   ```

   Alternatively, run the master SQL script directly with `psql`:

   ```bash
   psql "$DATABASE_URL" -f sql/init.sql
   ```

5. **Populate realistic sample data**

   Runs all seeders in foreign-key dependency order (`BASE_SEED = 302`, deterministic, skips already-populated tables):

   ```bash
   python -m seed
   ```

6. **Run the Flask application**

   ```bash
   python app.py
   ```

   Open `http://127.0.0.1:5000` in your browser.
   Set `FLASK_DEBUG=1` in `.env` only if you want Flask's reloader during local development.

## Tests (NFR-05)

The tests insert and delete rows, so they only run against a **local**, seeded database
(a remote `DATABASE_URL`, such as Neon, is refused):

```bash
uv sync                # also installs pytest and pytest-cov
uv run pytest --cov    # fails below 80% coverage
```

Coverage, accessibility and Lighthouse results: [docs/NFR_EVIDENCE.md](docs/NFR_EVIDENCE.md).

## Demo Accounts (created by `python -m seed`)

All three demo accounts use the password **`Brotatos123!`**:

| Role | E-mail | Purpose |
| --- | --- | --- |
| `admin` | `admin@brotatos.test` | Organizer verification, category management (Q-03, Q-10), all-event oversight |
| `organizer` | `organizer@brotatos.test` | Event, venue, ticket category CRUD, sales dashboard (Q-06), attendee check-in (Q-04) |
| `user` | `user@brotatos.test` | Personalized feed (Q-01), favorites, following, ticket purchase & refunds (Q-07), organizer application |

## Project Structure

```text
BBF302-Brotatos/
├── app.py                 # Flask entrypoint, blueprint registration, session hook, startup tasks
├── db.py                  # psycopg3 connection helper and transactional schema initializer
├── pyproject.toml         # Project metadata and dependencies
├── .env.example           # Required environment variable template
├── er-diagram.md / .png   # Data model documentation and relational diagram
├── sql/
│   ├── init.sql           # Master psql script executing all 10 table scripts in FK order
│   └── tables/            # 10 idempotent PostgreSQL DDL files (PK/FK/UNIQUE/CHECK/indexes)
├── seed/
│   ├── __main__.py        # Deterministic CLI seeder (`python -m seed [tables...]`)
│   └── *.py               # Table seeders (Faker tr_TR + raw parameterized SQL)
├── crud/                  # Raw-SQL data access & complex queries Q-01..Q-10 (no ORM)
├── routes/                # Flask Blueprints & auth decorators (`_auth.py`)
├── templates/             # Jinja2 templates inheriting from `base.html`
└── static/
    └── sandbox.css        # Application stylesheet
```
