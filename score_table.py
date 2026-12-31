#!/usr/bin/env python3
"""Count the shows on your MyAnimeList by score and status (standard library only).

  python3 score_table.py    print the counts as a Markdown table

Needs a login: python3 mal_auth.py login. It only reads your list.
"""
import argparse
import sys
from collections import Counter

from mal_auth import API_URL, AuthError, get_access_token, request_json

STATUSES = {"watching": "Watching", "completed": "Completed", "on_hold": "On Hold",
            "dropped": "Dropped", "plan_to_watch": "Plan to Watch"}
SCORES = range(10, -1, -1)  # MAL uses 0 for unscored


def count_list():
    """Return {(status, score): number of shows} for the whole list."""
    token = get_access_token()
    entries = {}
    url = f"{API_URL}/users/@me/animelist?limit=1000&nsfw=true&fields=list_status"
    while url:
        page = request_json(url, token=token)
        for item in page["data"]:
            status = item["list_status"]
            entries[item["node"]["id"]] = (status["status"], status["score"])
        url = (page.get("paging") or {}).get("next")
    return Counter(entries.values())


def print_table(counts):
    def row(label, cells):
        print(f"| {label} | " + " | ".join(str(cell) for cell in cells) + " |")

    row("Score", [*STATUSES.values(), "**Total**"])
    print("|---|" + "---:|" * (len(STATUSES) + 1))
    for score in SCORES:
        cells = [counts[status, score] for status in STATUSES]
        row(score or "Unscored", [*cells, f"**{sum(cells)}**"])
    totals = [sum(counts[status, score] for score in SCORES) for status in STATUSES]
    row("**Total**", [f"**{total}**" for total in [*totals, sum(counts.values())]])


def main():
    argparse.ArgumentParser(description=__doc__,
                            formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    try:
        print_table(count_list())
    except (AuthError, OSError) as error:
        sys.exit(f"Error: {error}")
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")


if __name__ == "__main__":
    main()
