# Changelog

## 1.0.0 - 2026-12-23 - First public version

Fixes:

- Branches and tags containing "/" are resolved correctly.
- /blob/ addresses, .git suffixes, query strings and names with spaces, # or % work.
- When a download failed, the error dialog never appeared.
- A failed download could leave a partial ZIP or damage an existing one.
- Very large repositories: a sub-folder address now works instead of failing.
- All files come from one commit, even if the branch changes during the download.
- Clear messages for rate limits, missing repositories and bad tokens; the token is never shown.
- Asks before replacing an existing file you did not pick with Browse.
