# yerel. · Flask frontend

Base commit `ec67167cae3f722c3c797ad036d29095665a8f5d` on Makelfy/BBF302-Brotatos. The package contains only changed or added files. Keep the existing routes, CRUD modules, unchanged templates and static files. No Node build, dependency changes or database migration are needed. Review any overlapping templates before applying the patch.

## Integration

- The shared layout uses the existing Flask endpoints, current_user and flashed messages. Account links live under the name menu. The obsolete demo account switcher is absent. Keep PR #25’s server-side changes when integrating with main.
- The home cards set category to a category name. The event list preselects this exact category. Text search uses q. Align these parameters with FR-01 once the backend contract is available. This does not implement the SQL search required by FR-01. Supply an optional trusted image_url per event or use the bundled category artwork.
- Event detail posts qty_<ticket_category_id> to orders.buy_action. Only on-sale categories with remaining capacity are selectable. Totals are previews. Validate quantities, permissions, stock and prices on the server. Payment remains a separate POST on order detail. The orders list links to ticket codes and attendee editing.
- Categories retain Q-03 and Q-10. Venue editing respects can_manage and event_count. Keep server validation and flash messages.
- FR-15 uses templates/users/admin.html and the registered admin_users blueprint. GET /admin/users accepts q, role, status and page. Each POST carries q, role_filter, status and page. The role action also sends role. Activate, deactivate and delete use their own endpoints. Keep server authorization and data checks. The browser hides self actions and restricts deletion and organizer assignment. Use server-side CSRF protection before production.
- Keep PR #27’s Flask error handlers. Both use templates/error.html with code, title and message. Without these handlers Flask uses its default error pages. The organizer status filter appears when status_filter is provided by PR #27.
- Organizer discovery, Q-05 statistics, Q-09 rankings, follow actions, approval, event management, check-in and Q-06 sales use the shared layout. Server messages and data values retain the language of the backend. The design uses locally available Inter with Arial fallback.

## Applying V5

- For furkan/frontend-v4 at 97ade88, use git apply --check and then git apply --index with Yerel_V4_to_V5.patch. This removes the obsolete templates/403.html.
- For a clean checkout at ec67167, overlay the full ZIP instead. Keep unrelated files. Do not overlay this archive on a newer main without reconciling overlapping changes.
- Keep the standalone preview outside the project. It simulates navigation with sample accounts and does not write data.
- PR #25 and #27 were tested in a separate working copy with mock data. Their Python changes are not in this frontend delivery. Preserve the secret key check, role helpers, event completion, accessibility landmarks and shared HTTP error handlers on integration.
- Test against PostgreSQL before merging. The browser checks cover 360, 768 and 1440 px. The event detail management link is shown only when can_manage is true. Public ticket selection remains available.

## Guest and account flow

- The ZIP and patch each contain the entire frontend relative to ec67167. Use just one. The standalone preview starts in guest mode. Its sample sign-in and registration simulate navigation only.
- POST /login uses email and password. POST /register adds full_name, optional phone and confirm_password. The server opens a session on success. POST /logout ends it. No new endpoints or authentication dependencies are required.
- Ticket, favorite and follow links carry an event or organizer ID across both forms. With JavaScript and sessionStorage enabled, the tab returns to the corresponding public detail page on successful login or registration. The ID expires after five minutes. No password, ticket quantity or pending action is stored. Without browser storage the default destinations remain /organizers and /profile.
- Flask test sessions and browser checks used mock accounts. Verify persistence and the existing password checks on the team's test PostgreSQL database before deployment.
