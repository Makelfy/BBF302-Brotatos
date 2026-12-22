# Contributing

Short rules for the team.

1. **Start from `main`.** Name the branch `yourname/topic`, for example `omer/m4-readme`.
2. **One topic per pull request.** Say what changed, why, and how you checked it.
   Another team member reads it before it is merged. Do not push to `main`.
3. **Tests must pass.** Run `uv run pytest --cov`. It fails below 80% coverage.
   GitHub Actions runs the same tests on every pull request. Add a test for each new rule.
4. **Use a local database only.** The tests insert and delete rows, so never run them on the
   shared database. They refuse a `DATABASE_URL` that is not on your computer.
5. **Never commit `.env`** or any password. `.env.example` holds only placeholders.

## Code rules

- Raw SQL only, no ORM. SQL lives in `crud/`, `seed/` and `sql/`; page code in `routes/` should call functions in `crud/`.
- Always pass values as query parameters (`%(name)s`). Never put user input into the SQL text.
- Scripts in `sql/tables/` must be safe to run again on an existing database.
- Every POST form needs `{{ csrf_field() }}`.
- Every page that changes data checks the role on the server (`routes/_auth.py`).
- If you change a table, update `er-diagram.md` too.
