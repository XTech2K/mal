# MyAnimeList season lineup

Takes a plain-text list of shows for an upcoming season and:

1. matches each one to MyAnimeList (MAL)
2. adds its premiere date in US Eastern time, such as `(Wed, 01/13)`
3. sorts each section by date, then alphabetically
4. adds the shows to your MAL list as "Plan to Watch", tagged with the season (such as "Winter 2027")

You can have Claude do it or run the script yourself. Claude also handles nicknames, unclear matches and missing dates by searching the web.

## Setup

You need Python 3.9 or later. There are no packages to install.

1. Copy `.env.example` to `.env` and fill in your MAL API client details.
2. Log in: `python3 mal_auth.py login`

Logins last about a month, so expect to log in again each season. Only adding shows to your list and the score table need a login. To check it, run `python3 mal_auth.py status`.

## Lineup format

The first line names the season and year. Lines ending in a colon start a section, and every other line is a show.

```
Winter 2027 Lineup
Definite:
Spice and Wolf S2

Maybe:
Green Yuri
Murcielago
```

## With Claude

Start Claude Code in this directory and paste your lineup, or type `/season-lineup` followed by it. Claude will:

1. match the shows and look up anything unclear
2. post the dated, sorted lineup
3. check your login, and ask you to log in if it has expired
4. add the shows to your list

Say "dates only" if you don't want anything added to your list.

## On your own

Save your lineup as a text file, such as `lineup.txt`, then:

**1. Match the shows**

```
python3 season_lineup.py match lineup.txt
```

This downloads the season if needed and saves the matches to a temporary file, `lineups/<year>-<season>.json`. If a match is unclear, pick a suggestion, type a MAL ID, or press Enter to skip. Read through the `matched:` lines, since a confident match can still be wrong. To fix one, change its `id` in the file.

**2. Fill in missing dates**

`match` lists any shows whose date needs looking up. Find the Japanese air time online and add it to the show in the lineup file as `jst`, in Japan time:

```json
{"line": "Akazukin", "id": 64782, "jst": "2027-01-03 23:00"}
```

Japanese schedules often use times past 24:00. For example, Jan 3 at 25:05 is `2027-01-04 01:05`.

**3. Print the lineup**

```
python3 season_lineup.py format lineups/2027-winter.json
```

If you only want the dates, add `--delete` to remove the lineup file afterward.

Shows without a match or a date go at the end of their section, with a warning.

**4. Add the shows to your list**

```
python3 mal_auth.py status
python3 season_lineup.py add lineups/2027-winter.json --dry-run
python3 season_lineup.py add lineups/2027-winter.json
```

`--dry-run` shows what would be added without changing anything. Shows already in Plan to Watch get the season tag and keep their other tags. Shows with any other status are left alone.

Once everything is saved, `add` deletes the lineup file. If something goes wrong, it keeps the file so you can try again.

### Good to know

- To see every show in a season with its MAL ID, or to update saved air dates, run `python3 season_lineup.py fetch 2027 winter`.
- Seasons are `winter`, `spring`, `summer` and `fall`.
- `match` won't replace an existing lineup file unless you add `--force`, which discards any edits you made to it.
- A MAL start date is sometimes an early streaming debut in Japan, not the regular TV premiere.

## Score table

`python3 score_table.py` counts the shows on your list by score and status, and prints a Markdown table. It needs a login, and only reads your list. With Claude, type `/score-table`.

## Files

- `season_lineup.py`: the lineup script
- `score_table.py`: the score table script
- `mal_auth.py`: MAL login
- `.claude/skills/`: the steps Claude follows for each script
- `.env`, `.tokens.json`, `.cache/`, `lineups/`: your API details, login, saved season data and temporary lineup files (not committed to git)
