---
name: theme-songs
description: Find YouTube links to the full official audio of anime opening and ending themes, for the shows the user is watching on MyAnimeList by default, or for shows picked by status, season, score, title or recency. Can also copy the links or a full table to the clipboard for Google Sheets. Use whenever the user asks for the openings, endings, OPs, EDs or theme songs of their shows or of a particular anime.
argument-hint: "[criteria, such as: completed shows from fall 2026 scored 8+, copy the links]"
---

# Theme songs

1. Turn the user's criteria into options. With no criteria, use none: the default is every show they're currently watching.

   | They ask for | Option |
   |---|---|
   | A status | `--status completed` (or `watching`, `on_hold`, `dropped`, `plan_to_watch`, `any`) |
   | A premiere season or year | `--season "fall 2026"` or `--season 2026` |
   | Their score | `--score 10` or `--score 8-10` ("8 or higher" is `8-10`) |
   | A show on their list | `--title "frieren"` |
   | The latest few | `--limit 5` (most recently updated on their list) |
   | A show that isn't on their list | `--find "name"` to get its MAL id, then `--id 52991` (repeatable) |
   | To copy the links, or paste them into a sheet | `--copy` (links only, one per row) |
   | To copy a table, or everything | `--copy table` (header row, then show, type, song, artist, episodes, link and note) |

   Options combine, except that `--id` ignores the others. If they give criteria but no status, add `--status any`, since the script otherwise only looks at watching shows. For several titles or statuses, do one run each and merge the results. Each `--copy` replaces the clipboard, so when copying, use a single run where the options allow (such as several `--id`s); otherwise tell them which run was copied. If `--title` finds nothing, try `--find`; if it's unclear which show they mean, ask.
2. From the project root, run `.venv/bin/python theme_songs.py` with those options. It only reads the list. If the criteria could match dozens of shows, use a 10-minute timeout.
3. Post the results in your reply, since the user may not see the command output. Keep the Openings and Endings groups, with the show title, song and plain youtube.com link on each line. Include the ones with no link and the reason, and keep any "check" notes. Don't fill gaps with links from elsewhere unless they ask.
   If you used `--copy`, say what was copied and that they can click a cell in Sheets and press Ctrl+V. For `--copy` without `table`, point out any "check" links, since they're copied without the note. Only use `--copy` when they ask, because it replaces what's on their clipboard.
4. If something goes wrong:
   - "ytmusicapi is missing": run the setup command it prints, then try again.
   - "Not logged in", HTTP 401, or an HTTP 400 that mentions the token: ask the user to run `python3 mal_auth.py login` in their own terminal.
   - `--find` says the name is too short: use the show's longer or Japanese title.
   - "search failed" on some lines, or shows that couldn't be loaded: run it once more. If most still fail, YouTube Music may have changed: update with `.venv/bin/pip install -U -r requirements.txt`.
   - "No shows on your list match": say so, with the criteria you used.
