# Changelog

## 1.0.0

First release of this fork. Requires Home Assistant 2025.8.0 or later.

- Chore and flatmate sensors, chore point statistics, a known-due-date calendar, and
  completion events. Completion attribution comes from Flatastic history when available.
- Optional to-do lists for chores assigned to each flatmate. Chore reminder and completion
  actions check Home Assistant permissions on the target sensors. Completion checks the
  current assignment before writing and lets Flatastic choose the next assignee.
- Shopping list to-do entity for adding an item with its quantity, changing its purchased
  status and deleting exact selected items. A notification entity posts to the WG board.
- Balance and settlement sensors refresh independently and are disabled by default.
- A rejected client version can be overridden during setup or re-authentication. Roster
  outages preserve existing links between Flatastic flatmates and Home Assistant people.
- Diagnostics export feed health, field types and counts. API requests reject redirects and
  avoid retrying writes.
- An unconfirmed chore completion blocks a second write for the same chore state for two
  minutes, then allows a retry if Flatastic still shows the old state.
- Chore sensors no longer expose `next_person` / `next_person_id`; use `assigned_person`.
- English and German translations. HACS installs from tagged source.
