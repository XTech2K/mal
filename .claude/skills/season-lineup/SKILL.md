---
name: season-lineup
description: Match a seasonal anime lineup (a title line such as "Xander Winter 2027 Lineup", then sections ending in colons with one show per line) to MyAnimeList, add US Eastern premiere dates, sort each section, and add the shows to the user's list as Plan to Watch. Use whenever the user pastes a lineup like this or asks to run the season process again.
---

# Season lineup

Run everything from the project root. `season_lineup.py` does the API calls, date conversion and sorting; you do the matching and research.

1. **Fetch the season** named in the first line: `python3 season_lineup.py fetch 2027 winter`. This is the only API call allowed for matching. Autumn is `fall`.
2. **Match each line** to a show using titles, English titles and synonyms. Lines are often abbreviations, nicknames or misspellings. If the best match is unclear, search the web, not the API. If it is still unclear, leave `id` null and tell the user. Never guess.
3. **Resolve every matched show marked `[CHECK: ...]`** with a web search for its Japanese broadcast and streaming times. A weekday mismatch usually means the start date is an early streaming debut. Keep MAL's start date, find the time for that date, and note the regular TV premiere for the user. If MAL's date is simply wrong, use the earliest confirmed release.
4. **Write `lineups/<year>-<season>.json`**, keeping the user's sections and exact line text. `lineups/2027-winter.json` is a complete example.
   - `id`: MAL ID, or null if unmatched
   - `jst`: optional `YYYY-MM-DD HH:MM` in Japan time, overriding MAL's date. Required for matched shows marked CHECK. Convert late-night times first: Jan 3 at 25:05 is `2027-01-04 01:05`.
5. **Format**: `python3 season_lineup.py format lineups/<file>.json`. It converts to US Eastern (including daylight saving), sorts by date, then alphabetically by line text for the same day, with undated shows last. Resolve warnings where possible. If only a date is known, with no time, leave `jst` out and tell the user the Japanese date.
6. **Add to the user's list**: `python3 season_lineup.py add lineups/<file>.json`. It skips shows already on the list, whatever their status, and verifies the result. Skip this step if the user only wants the dates. If login has expired, ask the user to run `python3 mal_auth.py login` in their own terminal.
7. **Reply** with the formatted lineup in a code block, then briefly: unmatched shows, less obvious matches, early streaming dates with their TV premieres (in Eastern), shows already on the list, and web sources.
