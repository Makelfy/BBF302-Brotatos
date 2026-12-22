# Changelog

Taken from the merged pull requests. Numbers like #35 are pull requests in this repository.
The milestone of an early pull request is not always written in it; those are grouped by date and topic.

## Milestone 4: final version (December 2026)

- Sign-in and session security, ended events are completed automatically (#25)
- Personal event feed Q-01 and co-purchase recommendations Q-02 (#22)
- Attendee list Q-04 and check-in at the door (#21)
- Organizer page with statistics Q-05 (#23) and most-followed organizers Q-09 (#24)
- Events with tickets left Q-08 (#20), with search by word, category, date and price (#36)
- User management for admins, indexes and speed measurement with 10 times the data (#26)
- Role checks, security headers, accessibility (#27) and the first automated tests (#26, #27)
- Event changes respect venue capacity and ticket sale dates (#29)
- New responsive design in Turkish (#28)
- Faster sales dashboard Q-06 (#30)
- Admins can reject applications (#32); suspended organizers cannot sell or edit (#30, #33)
- CSRF tokens on every POST form (#34), 80% coverage gate and 92% coverage (#35)
- ER diagram updated for rejected applications (#37)
- Unpaid orders are cancelled after 15 minutes, so their seats are free again (#38)
- Speed measurement repeated with 10 times the data that follows the new rules (#39, #46)
- All times in Istanbul time (#40) and all messages in Turkish (#41)
- Lengths, numbers and dates of every form are checked on the server (#42)
- README with coverage and screenshots, tests run in GitHub Actions (#43)
- Daily sales page, ticket codes only after payment (#44)
- Rules between tables are enforced by the database: triggers, stricter checks, no overlapping events (#45)
- Races, deadlocks and missing checks fixed (#47, #48, #51, #52)
- The name Brotatos on every page (#49)
- Lowest price filter, attendance on "my tickets", deleting an organizer profile without events,
  SQL injection tests, unused code removed (#50)
- Clearer messages for a wrong phone or website, one date format, redirects only inside the site (#53)
- Venue search ignores letter case, clearer question before cancelling an event (#54)
- All tests also pass when a `.env` file exists (#55); `er-diagram.png` shows the final schema (#56)
- No failed cancellation when a payment arrives at the same moment, no second order after a double
  click, ticket codes only on paid orders, at most 10 tickets in an order even with plain SQL at
  the same moment, every venue in the venue list, Turkish pages for errors 405 and 413 (#57)

## Milestone 3: web application (December 2026)

- Create, read, update and delete functions in raw SQL (#7, #9, #13)
- Organizer profile and follow pages (#10), user and event pages (#15)
- Ticket orders: buy, pay, refund, my orders Q-07 (#16)
- Venue and ticket category pages, sales dashboard Q-06 (#17)
- Category and favorite pages, category statistics Q-03 and favorite conversion Q-10 (#18)
- Stricter database rule for ticket check-in (#19)

## Milestone 2: database (November to December 2026)

- SQL scripts for the 10 tables (#1, #3, #4, #5)
- Database connection helper and `sql/init.sql` (#2)
- Sample data generators for all tables (#6, #8, #11, #12, #13, #14)

## Milestone 1: proposal

- Requirements and the first data model. This was a document, so there is no code for it here.
  The later changes to the model are listed at the end of [er-diagram.md](er-diagram.md).
