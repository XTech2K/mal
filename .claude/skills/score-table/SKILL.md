---
name: score-table
description: Show a table counting the shows on the user's MyAnimeList by score (10 to 1, plus unscored) and status (Watching, Completed, On Hold, Dropped, Plan to Watch). Use whenever the user asks for their score table, score breakdown or distribution, or how many shows they have at a given score or status.
---

# Score table

1. From the project root, run `python3 score_table.py`. It reads the live list and changes nothing.
2. Post the table in your reply as is, since the user may not see the command output. If they only asked about one score or status, just answer that.
3. If it reports "Not logged in", or HTTP 400 or 401, the login has expired: ask the user to run `python3 mal_auth.py login` in their own terminal, then run the script again. Report any other error as it is.
