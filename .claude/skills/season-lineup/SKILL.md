---
name: season-lineup
description: Match a seasonal anime lineup (a title line such as "Xander Winter 2027 Lineup", then sections ending in colons with one show per line) to MyAnimeList, add US Eastern premiere dates, sort each section, and add the shows to the user's list as Plan to Watch with a season tag. Use whenever the user pastes a lineup like this or asks to run the season process again.
---

# Season lineup

Run everything from the project root. `season_lineup.py` does the API calls, date conversion and sorting; you do the matching and research. Skip its `match` command: it is for running the script by hand, and is less accurate than matching the shows yourself.

1. **Fetch the season** named in the first line: `python3 season_lineup.py fetch 2027 winter`. This is the only API call allowed for matching. Autumn is `fall`.
2. **Match each line** to a show using titles, English titles and synonyms. Lines are often abbreviations, nicknames or misspellings. If the best match is unclear, search the web, not the API. If it is still unclear, leave `id` null and tell the user. Never guess.
3. **Resolve every matched show marked `[CHECK: ...]`** with a web search for its Japanese broadcast and streaming times. A weekday mismatch usually means the start date is an early streaming debut. Keep MAL's start date, find the time for that date, and note the regular TV premiere for the user. If MAL's date is simply wrong, use the earliest confirmed release.
4. **Write `lineups/<year>-<season>.json`**, keeping the user's sections and exact line text. This is a temporary working file, deleted at the end of the process.
   ```json
   {"title": "Winter 2027 Lineup", "year": 2027, "season": "winter", "sections": [
     {"name": "Definite", "shows": [
       {"line": "Sekiro", "id": 65066},
       {"line": "Akazukin", "id": 64782, "jst": "2027-01-03 23:00"}
     ]}
   ]}
   ```
   - `id`: MAL ID, or null if unmatched
   - `jst`: optional `YYYY-MM-DD HH:MM` in Japan time, overriding MAL's date. Required for matched shows marked CHECK. Convert late-night times first: Jan 3 at 25:05 is `2027-01-04 01:05`.
5. **Format**: `python3 season_lineup.py format lineups/<file>.json`. It converts to US Eastern (including daylight saving), sorts by date, then alphabetically by line text for the same day, with undated shows last. Resolve warnings where possible. If only a date is known, with no time, leave `jst` out and tell the user the Japanese date.
6. **Post the formatted lineup** in a code block, then briefly: unmatched shows, less obvious matches, early streaming dates with their TV premieres (in Eastern), and web sources. Do this before touching the user's list. If the user only wants the dates, delete the lineup file and stop here.
7. **Check the login**: `python3 mal_auth.py status`. It renews the token if it can. Tokens last about a month, so expect this to fail most seasons.
   - "Logged in as ...": continue to step 8.
   - "Not logged in", or HTTP 400 or 401: the login has expired. Do not run `add`. Tell the user the shows have not been added yet, and ask them to run `python3 mal_auth.py login` in their own terminal and say when it's done. Then repeat this check and continue. Keep the lineup file until then, so nothing else needs redoing.
   - Any other error, such as "Could not reach MAL": this is not an expired login. Do not run `add`; report the error.
8. **Add to the user's list**: `python3 season_lineup.py add lineups/<file>.json`. It adds shows as Plan to Watch with a season tag such as `Winter 2027`. Shows already in Plan to Watch get the tag and keep their other tags; shows in any other status are left alone. It verifies the result, then deletes the lineup file. If it fails, the file is kept so it can be run again. Tell the user how many were added, how many were only tagged, and which were left alone. If the lineup from step 6 may not have been visible, include it again in the final reply.
