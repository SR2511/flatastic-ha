# Contributing

Thanks for helping. Issues and pull requests are welcome.

## Development setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
ruff check . && ruff format --check .
python -m pytest
```

Pull requests run the same checks in CI, plus `hassfest` and the HACS validation. `main` only
accepts changes through pull requests with passing checks; they are squash-merged.

When a change affects users, add a line to the `Unreleased` section of `CHANGELOG.md`
(create the section if it does not exist).

## Release checklist

Flatastic's API is unofficial. Local tests use simulated responses to check what the integration
sends and how it responds. Before publishing, verify these operations in a disposable flat or
with the agreement of everyone affected.

| Operation | Live behavior to confirm |
|---|---|
| Remind a chore | Flatastic delivers the reminder to the assignee |
| Complete a chore | Flatastic advances its own rotation and credits the correct account for both assignee and explicitly attributed completions |
| Post a shout | The message appears once on the shared board |
| Add, tick, untick and delete shopping items | The amount appears when creating items, status changes take effect, and deletion affects only the selected items |

Confirm the live behavior and pass tag validation before publishing a GitHub release. The tag
workflow verifies the version against the manifest. Home Assistant 2025.8.0
and 2026.10.4 use pinned pytest harnesses in CI. The current stable release, 2026.12.2, runs a
separate setup and unload smoke test because the newest published pytest harness pins 2026.10.4.

To release: set the version in `custom_components/flatastic/manifest.json`, rename the
`Unreleased` section in `CHANGELOG.md` to that version, merge, then push a `vX.Y.Z` tag on `main`.
The release workflow checks the tag against the manifest and creates the GitHub release with the
changelog section as notes.
