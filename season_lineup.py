#!/usr/bin/env python3
"""Seasonal lineup helper (standard library only).

  python3 season_lineup.py fetch 2027 winter       list every show in a season (one API call)
  python3 season_lineup.py match lineup.txt        turn a plain-text lineup into lineups/X.json
  python3 season_lineup.py format lineups/X.json   print the dated, sorted lineup
  python3 season_lineup.py add lineups/X.json      add the matches as Plan to Watch, tagged with the season
  python3 season_lineup.py add X.json --dry-run    show what would be added

`match` is optional: it suggests shows by comparing titles and asks about unclear ones.
Lineup files are temporary: `add` deletes the file once everything is saved, and
`format --delete` deletes it after printing. `add --dry-run` keeps it.
`match` and `format` use the season saved by `fetch`; `match` fetches it if needed.
The full workflow and lineup file format are in .claude/skills/season-lineup/SKILL.md.
"""
import argparse
import json
import math
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from difflib import SequenceMatcher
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


def download(year, season):
    """Fetch a season in one API call and save it."""
    query = urllib.parse.urlencode({"limit": 500, "nsfw": "true", "fields": FIELDS})
    result = api(f"{API_URL}/anime/season/{year}/{season}?{query}",
                 {"X-MAL-CLIENT-ID": load_config()["MAL_CLIENT_ID"]})
    nodes = [item["node"] for item in result["data"]]
    CACHE.mkdir(exist_ok=True)
    cache_file(year, season).write_text(json.dumps(nodes, ensure_ascii=False, indent=1))
    if (result.get("paging") or {}).get("next"):
        print("WARNING: MAL has more shows than fit in one call", file=sys.stderr)
    return nodes


def fetch(year, season):
    nodes = download(year, season)
    for n in nodes:
        alt = n.get("alternative_titles") or {}
        broadcast = n.get("broadcast") or {}
        when = " ".join(filter(None, (n.get("start_date"), broadcast.get("day_of_the_week"),
                                      broadcast.get("start_time"))))
        problem = date_problem(n)
        print(n["id"], n["title"], alt.get("en") or "-", "; ".join(alt.get("synonyms") or []) or "-",
              n["media_type"], when + (f" [CHECK: {problem}]" if problem else ""), sep=" | ")
    print(f"{len(nodes)} shows")


SURE_SCORE = 0.85  # accept without asking at or above this...
SURE_MARGIN = 0.1  # ...if the runner-up is at least this far behind
MIN_SCORE = 0.4  # don't suggest anything below this


def words(text):
    text = unicodedata.normalize("NFKD", text).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.findall(r"\w+", text.replace("_", " "))


def split_season(text):
    """Return (words without the season marker, season number or None)."""
    pattern = r"\b(?:s|season )(\d+)\b|\b(\d+)(?:st|nd|rd|th) season\b"
    joined = " ".join(words(text))
    found = re.search(pattern, joined)
    number = int(found.group(1) or found.group(2)) if found else None
    return re.sub(pattern, " ", joined).split(), number


class Matcher:
    """Score lineup lines against every title, English title and synonym in a season."""

    def __init__(self, nodes):
        self.shows = []
        counts = {}
        for node in nodes:
            alt = node.get("alternative_titles") or {}
            names = [node["title"], alt.get("en"), *(alt.get("synonyms") or [])]
            parsed = [split_season(name) for name in names if name]
            self.shows.append((node, [w for w, _ in parsed], {n for _, n in parsed if n}))
            for word in {w for name, _ in parsed for w in name}:
                counts[word] = counts.get(word, 0) + 1
        # Rare words identify a show better than common ones like "isekai" or "no".
        self.weights = {w: math.log(1 + len(nodes) / n) for w, n in counts.items()}
        self.rarest = math.log(1 + len(nodes))

    def rank(self, line):
        """Return [(score, node)], best first."""
        query, season = split_season(line)
        if not query:
            return []
        weights = [self.weights.get(w, self.rarest) for w in query]
        closeness = {}

        def close(a, b):
            if (a, b) not in closeness:
                ratio = 1.0 if a == b else SequenceMatcher(None, a, b).ratio()
                closeness[a, b] = ratio if ratio >= 0.8 else 0.0
            return closeness[a, b]

        ranked = []
        for node, names, seasons in self.shows:
            best = 0.0
            for name in names:
                if name:
                    hits = sum(weight * max(close(q, w) for w in name)
                               for q, weight in zip(query, weights))
                    best = max(best, hits / sum(weights) + (0.1 if name == query else 0))
            if season and season not in seasons:
                best -= 0.3
            if best >= MIN_SCORE:
                ranked.append((best, node))
        return sorted(ranked, key=lambda item: -item[0])


def is_sure(ranked):
    return bool(ranked) and ranked[0][0] >= SURE_SCORE and (
        len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= SURE_MARGIN)


def parse_lineup(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    title = lines[0] if lines else ""
    season = re.search(r"\b(winter|spring|summer|fall|autumn)\b", title, re.I)
    year = re.search(r"\b(20\d\d)\b", title)
    if not season or not year:
        raise AuthError('The first line must name the season, e.g. "Winter 2027 Lineup"')
    name = season.group(1).lower().replace("autumn", "fall")
    lineup = {"title": title, "year": int(year.group(1)), "season": name, "sections": []}
    for line in lines[1:]:
        if line.endswith(":"):
            lineup["sections"].append({"name": line[:-1].rstrip(), "shows": []})
        elif not lineup["sections"]:
            raise AuthError(f'"{line}" comes before any section (a line ending in a colon)')
        else:
            lineup["sections"][-1]["shows"].append({"line": line, "id": None})
    return lineup


def ask(line, options, nodes):
    """Let the user settle an unclear match. Returns a MAL ID or None."""
    print(f"\n{line}: " + ("which one?" if options else "no suggestions"))
    for number, node in enumerate(options, 1):
        print(f"  {number}. {node['title']} [{node['id']}]")
    while True:
        answer = input("  Number, MAL ID, or Enter to skip: ").strip()
        if not answer:
            return None
        if answer.isdecimal():
            value = int(answer)
            if 1 <= value <= len(options):
                return options[value - 1]["id"]
            if value in nodes:
                return value
        print("  That isn't one of the options or an ID from this season.")


def match(path, force, prompt):
    lineup = parse_lineup(Path(path).read_text(encoding="utf-8-sig"))
    year, season = lineup["year"], lineup["season"]
    output = ROOT / "lineups" / f"{year}-{season}.json"
    if output.exists() and not force:
        raise AuthError(f"{output} already exists. Use --force to replace it.")
    saved = cache_file(year, season)
    nodes = json.loads(saved.read_text()) if saved.exists() else download(year, season)
    by_id = {n["id"]: n for n in nodes}
    matcher = Matcher(nodes)
    shows = [show for section in lineup["sections"] for show in section["shows"]]
    unclear, used = [], {}
    for show in shows:
        ranked = matcher.rank(show["line"])
        if is_sure(ranked) and ranked[0][1]["id"] not in used:
            show["id"] = ranked[0][1]["id"]
            used[show["id"]] = show["line"]
            print(f"matched: {show['line']} -> {ranked[0][1]['title']}")
        else:
            unclear.append((show, [node for _, node in ranked[:5]]))
    for show, options in unclear:
        if prompt:
            choice = ask(show["line"], options, by_id)
            while choice in used:
                print(f"  Already used for {used[choice]}.")
                choice = ask(show["line"], options, by_id)
            if choice is not None:
                show["id"] = choice
                used[choice] = show["line"]
        else:
            ideas = "; ".join(f"{n['title']} [{n['id']}]" for n in options) or "no suggestions"
            print(f"UNCLEAR: {show['line']}: {ideas}")
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(lineup, ensure_ascii=False, indent=2) + "\n")
    print(f"\nMatched {len(used)} of {len(shows)}. Saved {output}")
    for show in shows:
        problem = show["id"] and date_problem(by_id[show["id"]])
        if problem:
            print(f'Look up the date and add "jst": {show["line"]} ({problem})')
    print("Check the matches above, then run format.")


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


def delete_lineup(path):
    Path(path).unlink()
    print(f"Deleted {path}", file=sys.stderr)


def format_lineup(path, delete):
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
            text = f"{line} ({day:%a, %m/%d})" if day else line
            # Undated shows go last; same-day shows are alphabetical by line text.
            rows.append(((day or date.max, line.casefold()), text))
        rows.sort(key=lambda row: row[0])
        blocks.append("\n".join([f"{section['name']}:"] + [text for _, text in rows]))
    print(lineup["title"] + "\n" + "\n\n".join(blocks))
    for warning in warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    if delete:
        delete_lineup(path)


def my_list(headers):
    """Return {MAL ID: (status, tags)} for the whole list."""
    entries = {}
    url = f"{API_URL}/users/@me/animelist?limit=1000&nsfw=true&fields=list_status%7Btags%7D"
    while url:
        page = api(url, headers)
        for item in page["data"]:
            status = item["list_status"]
            entries[item["node"]["id"]] = (status["status"], status.get("tags") or [])
        url = (page.get("paging") or {}).get("next")
    return entries


def add(path, dry_run):
    lineup, nodes = load_lineup(path)
    headers = {"Authorization": f"Bearer {get_access_token()}"}
    current = my_list(headers)
    ids = [s["id"] for sec in lineup["sections"] for s in sec["shows"] if s.get("id") is not None]
    season_tag = f"{lineup['season'].title()} {lineup['year']}"
    expected = {}
    for anime_id in ids:
        title = nodes[anime_id]["title"]
        status, tags = current.get(anime_id, (None, []))
        if status and status != "plan_to_watch":  # leave shows in any other status alone
            print(f"unchanged, already {status}: {title}")
            continue
        if season_tag.casefold() in (tag.casefold() for tag in tags):
            print(f"unchanged, already tagged: {title}")
            continue
        # MAL replaces every tag on update, so send the existing ones too.
        new_tags = [*tags, season_tag]
        form = {"tags": ",".join(new_tags)}
        if not status:
            form["status"] = "plan_to_watch"
        if not dry_run:
            api(f"{API_URL}/anime/{anime_id}/my_list_status", headers, form, "PATCH")
            expected[anime_id] = new_tags
            time.sleep(0.5)
        action = "tag" if status else "add and tag"
        done = "tagged" if status else "added and tagged"
        print(f"{'would ' + action if dry_run else done} {season_tag}: {title}")
    if expected:
        final = my_list(headers)
        wrong = []
        for anime_id, tags in expected.items():
            status, saved = final.get(anime_id, (None, []))
            if status != "plan_to_watch" or set(saved) != set(tags):
                wrong.append(nodes[anime_id]["title"])
        if wrong:
            raise AuthError("Not saved as expected: " + ", ".join(wrong))
        print(f"Verified {len(expected)} updated. List size {len(current)} -> {len(final)}.")
    if not dry_run:
        delete_lineup(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("fetch")
    p.add_argument("year", type=int)
    p.add_argument("season", choices=SEASONS)
    p = commands.add_parser("match")
    p.add_argument("lineup", help="text file with the lineup")
    p.add_argument("--force", action="store_true", help="replace an existing lineup file")
    p.add_argument("--no-prompt", action="store_true", help="list unclear shows without asking")
    p = commands.add_parser("format")
    p.add_argument("lineup")
    p.add_argument("--delete", action="store_true", help="delete the lineup file after printing")
    p = commands.add_parser("add")
    p.add_argument("lineup")
    p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "fetch":
            fetch(args.year, args.season)
        elif args.command == "match":
            match(args.lineup, args.force, sys.stdin.isatty() and not args.no_prompt)
        elif args.command == "format":
            format_lineup(args.lineup, args.delete)
        else:
            add(args.lineup, args.dry_run)
    except AuthError as error:
        sys.exit(f"Error: {error}")
    except OSError as error:
        sys.exit(f"Error: {error}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelled.")


if __name__ == "__main__":
    main()
