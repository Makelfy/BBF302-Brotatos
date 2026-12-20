# yerel. · Flask frontend

Base commit `ec67167cae3f722c3c797ad036d29095665a8f5d` on Makelfy/BBF302-Brotatos. The package contains only changed or added files. Keep the existing routes, CRUD modules, unchanged templates and static files. No Node build, dependency changes or database migration are needed. Review any overlapping templates before applying the patch.

## Integration

- The shared layout uses the existing Flask endpoints, current_user and flashed messages. Account links live under the name menu. SHOW_DEMO_SWITCHER defaults to off in the UI. This does not secure /dev/switch-user. Restrict that route server-side outside a trusted demo environment.
- Event discovery filters the returned events in the browser. This does not implement the SQL search required by FR-01. Supply an optional trusted image_url per event or use the bundled category artwork.
- Event detail posts qty_<ticket_category_id> to orders.buy_action. Only on-sale categories with remaining capacity are selectable. Totals are previews. Validate quantities, permissions, stock and prices on the server. Payment remains a separate POST on order detail. The orders list links to ticket codes and attendee editing.
- Categories retain Q-03 and Q-10. Venue editing respects can_manage and event_count. Keep server validation and flash messages.
- FR-15 uses templates/users/admin.html and the registered admin_users blueprint. GET /admin/users accepts q, role, status and page. Each POST carries q, role_filter, status and page. The role action also sends role. Activate, deactivate and delete use their own endpoints. Keep server authorization and data checks. The browser hides self actions and restricts deletion and organizer assignment. Use server-side CSRF protection before production.
- Return render_template("403.html"), 403 from the team's HTTP 403 handler to enable the custom error screen.
- Organizer discovery, Q-05 statistics, Q-09 rankings, follow actions, approval, event management, check-in and Q-06 sales use the shared layout. Server messages and data values retain the language of the backend. The design uses locally available Inter with Arial fallback.

## Applying the frontend

Start from the referenced furkan/admin-users-nfr07 revision or compare any later changes first. Choose one method.

- Run git apply --check followed by git apply with the same Yerel_Frontend_v3.patch path in a clean local branch. Stage and review changes locally.
- Alternatively, compare the ZIP contents against your checkout and overlay the supplied paths. Do not replace the whole templates or static directory.

The standalone Turkish preview is for review only and must stay outside Flask templates. Its 42 examples include alternate states of the same screen. FR-15 uses sample accounts. No submitted data is saved.

## Verification scope

All Jinja templates compiled. Sample rendering used Flask with an isolated mock database driver. Rendered internal links and form actions were matched against the Flask URL map including FR-15. Browser checks covered 360, 768 and 1440 px, local images, search filters, quantity fields, total and order limit. FR-15 tests use Flask sessions and mocked CRUD functions. No real writes, live database or payments were tested.

## V4 guest flow

- The ZIP and patch each contain the entire frontend relative to ec67167. Use just one. The standalone preview starts in guest mode. Its sample sign-in and registration simulate navigation only.
- POST /login uses email and password. POST /register adds full_name, optional phone and confirm_password. The server opens a session on success. POST /logout ends it. No new endpoints or authentication dependencies are required.
- Ticket, favorite and follow links carry an event or organizer ID across both forms. With JavaScript and sessionStorage enabled, the tab returns to the corresponding public detail page on successful login or registration. The ID expires after five minutes. No password, ticket quantity or pending action is stored. Without browser storage the default destinations remain /organizers and /profile.
- Flask test sessions and browser checks used mock accounts. Verify persistence and the existing password checks on the team's test PostgreSQL database before deployment.
