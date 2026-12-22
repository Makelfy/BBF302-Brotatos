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
- Sample data generators for all tables (#6, #8, #11, #13, #14)

## Milestone 1: proposal

- Requirements and the first data model. This was a document, so there is no code for it here.
  The later changes to the model are listed at the end of [er-diagram.md](er-diagram.md).
