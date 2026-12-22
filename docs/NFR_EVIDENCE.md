# NFR evidence (Milestone 4)

Measured on 22 December 2026 with a local PostgreSQL 17 database filled by `python -m seed`.

## NFR-05: test coverage

`uv run pytest --cov`: **121 tests passed, 92% coverage** (statements and branches of
`app.py`, `db.py`, `crud/` and `routes/`). The run fails below 80%.

| File | Coverage |
| --- | --- |
| app.py | 86% |
| crud/admin_users.py | 97% |
| crud/attendee.py | 97% |
| crud/category.py | 96% |
| crud/event.py | 100% |
| crud/favorite.py | 95% |
| crud/follow.py | 96% |
| crud/organizer_profile.py | 100% |
| crud/ticket_category.py | 93% |
| crud/ticket_order.py | 100% |
| crud/users.py | 49% |
| crud/venue.py | 92% |
| db.py | 65% |
| routes/_auth.py | 100% |
| routes/_csrf.py | 100% |
| routes/admin_users.py | 96% |
| routes/categories.py | 93% |
| routes/events.py | 96% |
| routes/favorites.py | 99% |
| routes/orders.py | 100% |
| routes/organizers.py | 96% |
| routes/tickets.py | 89% |
| routes/users.py | 93% |
| routes/venues.py | 89% |
| TOTAL | 92% |

`crud/users.py` is low because `list_users`, `change_user_role` and `set_user_active` are not
used by any page: the admin pages use `crud/admin_users.py`.

## NFR-08: accessibility

axe-core 4.10.2, rules WCAG 2.0 and 2.1 level A and AA, on all 32 pages as visitor, user,
organizer and admin, at 1280 px and 375 px: **0 violations** and no horizontal scrolling at 375 px.

Fixed because of the first scan: missing labels on filters, payment method and attendee name;
"İncele" button contrast (4.48:1, now dark green on lime). Input borders were also raised from
1.35:1 to at least 3.3:1, and animations stop when the system asks for reduced motion.

Automated checks find only part of the possible problems, so this is not a full WCAG AA
certification. No screen reader test was done.

## Lighthouse 12.8.2

Performance / accessibility / best practices, local server:

| Page | Mobile | Desktop |
| --- | --- | --- |
| Home | 99 / 100 / 100 | 100 / 100 / 100 |
| Events | 97 / 100 / 100 | 100 / 100 / 100 |
| Event detail | 100 / 100 / 100 | 100 / 100 / 100 |
| Login | 100 / 100 / 100 | 100 / 100 / 100 |
| Available tickets | 99 / 100 / 100 | 100 / 100 / 100 |
| My orders | 100 / 100 / 100 | 100 / 100 / 100 |
| Event management | 100 / 100 / 100 | 100 / 100 / 100 |
| Sales dashboard | 100 / 100 / 100 | 100 / 100 / 100 |
| Organizer applications | 100 / 100 / 100 | 100 / 100 / 100 |
| User management | 99 / 100 / 100 | 100 / 100 / 100 |

Local results do not include the network delay of a hosted server.

![Lighthouse, home page, mobile](evidence/lighthouse-home-mobile.png)
![Lighthouse, events page, mobile](evidence/lighthouse-events-mobile.png)
![Lighthouse, sales dashboard, mobile](evidence/lighthouse-sales-mobile.png)
