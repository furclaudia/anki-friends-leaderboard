# Friends Leaderboard (Anki add-on)

A corner button on Anki's main screen that opens a leaderboard of new cards,
study time, reviews and retention for a small group of friends.

- `src/` is the add-on's source.
- Stats sync through a Firebase Realtime Database (`/stats/<name>`).
- Each copy checks `latest.json` here when Anki opens. If `version` is higher
  than its own, it downloads the file listed, checks its SHA-256, and installs it.
  Your name lives in the add-on's `user_files/me.json`, which updates keep.

To publish an update: bump `VERSION` in `src/sync.py`, zip `src/` into
`releases/`, and update `latest.json` (version, file, sha256).
