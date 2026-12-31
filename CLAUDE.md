# MyAnimeList app
- Official API: `https://api.myanimelist.net/v2`. Public data needs the header `X-MAL-CLIENT-ID`; the user's own list needs `Authorization: Bearer <token>`.
- Credentials are in `.env`, OAuth tokens in `.tokens.json`. Both are gitignored. Never print or commit their contents.
- `mal_auth.py` handles OAuth. Use `from mal_auth import get_access_token`, which refreshes the token when needed. Login is interactive, so the user runs `python3 mal_auth.py login` in their own terminal.
- MAL only supports the `plain` PKCE method.
- `season_lineup.py` matches and dates the user's seasonal lineups. When they paste one, follow the `season-lineup` skill (`.claude/skills/season-lineup/SKILL.md`).
- `score_table.py` counts the user's list by score and status. See the `score-table` skill (`.claude/skills/score-table/SKILL.md`).
- `theme_songs.py` finds the full official YouTube audio for the openings and endings of the user's shows. Run it with `.venv/bin/python` (it needs `ytmusicapi`, from `requirements.txt`). See the `theme-songs` skill (`.claude/skills/theme-songs/SKILL.md`).
