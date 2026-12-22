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

## NFR-01: SQL injection input

`tests/test_sql_injection_inputs.py` puts `' OR '1'='1` into every query parameter that a page
reads, into the login form, and into 76 fields of the POST forms (each form once per field, as
visitor, user, organizer and admin). Results did not change, no request gave a server error, and
no request wrote more than one row (deleting an account also deletes its own follows and
favorites).

## NFR-03: accessibility

axe-core 4.10.2, rules WCAG 2.0, 2.1 and 2.2 level A and AA, on all 30 page routes as visitor,
user, organizer and admin, at 360, 768, 820, 1280 and 1920 px (405 page loads): **0 violations**.
axe could not decide the contrast of some texts (248 results over all loads, for example text on
a photo); these need a manual check. For the new rules of WCAG 2.2 also:

- target size (2.5.8): every target is at least 24x24 px or has enough free space around it;
- focus not obscured (2.4.11): moving with Tab through each page at 360 and 1280 px (at most
  60 stops per page) never put the focus on a completely hidden element;
- accessible authentication (3.3.8): password managers and paste work on the login, register
  and change password forms (`autocomplete` values, no paste blocking).

Fixed because of the first scan: missing labels on filters, payment method and attendee name;
"İncele" button contrast (4.48:1, now dark green on lime). Input borders were also raised from
1.35:1 to at least 3.3:1, and animations stop when the system asks for reduced motion.

Automated checks find only part of the possible problems, so this is not a full WCAG AA
certification. No screen reader test was done.

## NFR-08: screen widths

No page scrolls horizontally at 360, 768, 820, 1280 and 1920 px, as visitor, user, organizer and
admin, and no table or card has its own horizontal scrollbar. Measured with Chromium (Playwright)
at these widths, not by hand in the DevTools device mode.

## NFR-04: First Contentful Paint

Lighthouse 12.8.2, mobile, DevTools throttling with the values of Chrome's "Fast 4G" preset
(165 ms latency, 8.1 Mbit/s down, 1.35 Mbit/s up) and 4x CPU slowdown (mid-tier mobile), one run
per page on 21 pages, local server: **455 to 619 ms** (target: under 1000 ms). Slowest: the sales
dashboard as admin (619 ms), the event list (597 ms) and the event management as admin (555 ms).
A hosted server and database add their own delay, which is not included.

The older table below used Lighthouse's default slow 4G setting, which is stricter than NFR-04.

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
