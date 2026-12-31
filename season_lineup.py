#!/usr/bin/env python3
"""Seasonal lineup helper (standard library only).

  python3 season_lineup.py fetch 2027 winter       list every show in a season (one API call)
  python3 season_lineup.py format lineups/X.json   print the dated, sorted lineup
  python3 season_lineup.py add lineups/X.json      add the matches as Plan to Watch
  python3 season_lineup.py add X.json --dry-run    show what would be added

`format` reads the season saved by `fetch` and makes no API calls.
The full workflow and lineup file format are in .claude/skills/season-lineup/SKILL.md.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from mal_auth import API_URL, AuthError, get_access_token, load_config

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".cache"
JAPAN = ZoneInfo("Asia/Tokyo")
EASTERN = ZoneInfo("America/New_York")
SEASONS = ("winter", "spring", "summer", "fall")
FIELDS = "alternative_titles,start_date,broadcast,media_type"


def api(url, headers, form=None, method="GET"):
    data = urllib.parse.urlencode(form).encode() if form else None
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        body = error.read().decode(errors="replace")[:300]
        raise AuthError(f"MAL returned HTTP {error.code}: {body}") from error
    except urllib.error.URLError as error:
        raise AuthError(f"Could not reach MAL: {error.reason}") from error


def cache_file(year, season):
    return CACHE / f"{year}-{season}.json"


def date_problem(node):
    """Why MAL's date can't be converted as is, or None if it can."""
    start = node.get("start_date") or ""
    broadcast = node.get("broadcast") or {}
    if len(start) != 10:
        return "no exact start date"
    if not broadcast.get("start_time"):
        return "no air time"
    weekday = date.fromisoformat(start).strftime("%A").lower()
    if broadcast.get("day_of_the_week") != weekday:
        return f"start date is a {weekday}, but it airs on {broadcast.get('day_of_the_week')}"
    return None


def fetch(year, season):
    query = urllib.parse.urlencode({"limit": 500, "nsfw": "true", "fields": FIELDS})
    result = api(f"{API_URL}/anime/season/{year}/{season}?{query}",
                 {"X-MAL-CLIENT-ID": load_config()["MAL_CLIENT_ID"]})
    nodes = [item["node"] for item in result["data"]]
    CACHE.mkdir(exist_ok=True)
    cache_file(year, season).write_text(json.dumps(nodes, ensure_ascii=False, indent=1))
    for n in nodes:
        alt = n.get("alternative_titles") or {}
        broadcast = n.get("broadcast") or {}
        when = " ".join(filter(None, (n.get("start_date"), broadcast.get("day_of_the_week"),
                                      broadcast.get("start_time"))))
        problem = date_problem(n)
        print(n["id"], n["title"], alt.get("en") or "-", "; ".join(alt.get("synonyms") or []) or "-",
              n["media_type"], when + (f" [CHECK: {problem}]" if problem else ""), sep=" | ")
    print(f"{len(nodes)} shows")
    if (result.get("paging") or {}).get("next"):
        print("WARNING: MAL has more shows than fit in one call")


def load_lineup(path):
    lineup = json.loads(Path(path).read_text())
    if lineup["season"] not in SEASONS:
        raise AuthError(f"season must be one of {', '.join(SEASONS)}")
    saved = cache_file(lineup["year"], lineup["season"])
    if not saved.exists():
        raise AuthError(f"Run first: python3 season_lineup.py fetch {lineup['year']} {lineup['season']}")
    nodes = {n["id"]: n for n in json.loads(saved.read_text())}
    seen = {}
    for section in lineup["sections"]:
        for show in section["shows"]:
            anime_id = show.get("id")
            if anime_id is None:
                continue
            if anime_id not in nodes:
                raise AuthError(f"{show['line']}: ID {anime_id} is not in that season")
            if anime_id in seen:
                raise AuthError(f"{show['line']} and {seen[anime_id]} have the same ID")
            seen[anime_id] = show["line"]
    return lineup, nodes


def eastern_date(show, node):
    """Return (date or None, warning or None)."""
    if show.get("jst"):
        moment = datetime.strptime(show["jst"], "%Y-%m-%d %H:%M")
    else:
        problem = date_problem(node)
        if problem:
            return None, f'{problem}; look it up and set "jst"'
        moment = datetime.fromisoformat(f"{node['start_date']} {node['broadcast']['start_time']}")
    return moment.replace(tzinfo=JAPAN).astimezone(EASTERN).date(), None


def format_lineup(path):
    lineup, nodes = load_lineup(path)
    warnings, blocks = [], []
    for section in lineup["sections"]:
        rows = []
        for show in section["shows"]:
            line, day = show["line"], None
            if show.get("id") is None:
                warnings.append(f"{line}: no match")
            else:
                day, warning = eastern_date(show, nodes[show["id"]])
                if warning:
                    warnings.append(f"{line}: {warning}")
            text = f"{line} ({day:%A, %b} {day.day})" if day else line
            # Undated shows go last; same-day shows are alphabetical by line text.
            rows.append(((day or date.max, line.casefold()), text))
        rows.sort(key=lambda row: row[0])
        blocks.append("\n".join([f"{section['name']}:"] + [text for _, text in rows]))
    print(lineup["title"] + "\n" + "\n\n".join(blocks))
    for warning in warnings:
        print(f"WARNING: {warning}", file=sys.stderr)


def my_list(headers):
    entries = {}
    url = f"{API_URL}/users/@me/animelist?limit=1000&nsfw=true&fields=list_status"
    while url:
        page = api(url, headers)
        for item in page["data"]:
            entries[item["node"]["id"]] = item["list_status"]["status"]
        url = (page.get("paging") or {}).get("next")
    return entries


def add(path, dry_run):
    lineup, nodes = load_lineup(path)
    headers = {"Authorization": f"Bearer {get_access_token()}"}
    current = my_list(headers)
    ids = [s["id"] for sec in lineup["sections"] for s in sec["shows"] if s.get("id") is not None]
    added = []
    for anime_id in ids:
        title = nodes[anime_id]["title"]
        if anime_id in current:  # never overwrite an existing entry
            print(f"already {current[anime_id]}: {title}")
        elif dry_run:
            print(f"would add: {title}")
        else:
            api(f"{API_URL}/anime/{anime_id}/my_list_status", headers,
                {"status": "plan_to_watch"}, "PATCH")
            added.append(anime_id)
            print(f"added: {title}")
            time.sleep(0.5)
    if added:
        final = my_list(headers)
        missing = [nodes[i]["title"] for i in added if final.get(i) != "plan_to_watch"]
        if missing:
            raise AuthError("Not on the list after adding: " + ", ".join(missing))
        print(f"Verified {len(added)} added. List size {len(current)} -> {len(final)}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("fetch")
    p.add_argument("year", type=int)
    p.add_argument("season", choices=SEASONS)
    commands.add_parser("format").add_argument("lineup")
    p = commands.add_parser("add")
    p.add_argument("lineup")
    p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "fetch":
            fetch(args.year, args.season)
        elif args.command == "format":
            format_lineup(args.lineup)
        else:
            add(args.lineup, args.dry_run)
    except AuthError as error:
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
