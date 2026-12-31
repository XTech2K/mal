#!/usr/bin/env python3
"""Find the full official audio on YouTube for the themes of shows on your MyAnimeList.

  .venv/bin/python theme_songs.py                               shows you're watching
  .venv/bin/python theme_songs.py --status completed --limit 5  the 5 most recently updated completed shows
  .venv/bin/python theme_songs.py --status any --season "fall 2026" --score 8-10
  .venv/bin/python theme_songs.py --status any --title frieren  shows on your list by title
  .venv/bin/python theme_songs.py --find "cowboy bebop"         look up MAL ids for any show
  .venv/bin/python theme_songs.py --id 52991                    any show by its MAL id (repeatable)
  .venv/bin/python theme_songs.py --copy                        also copy the links, one per line
  .venv/bin/python theme_songs.py --copy table                  also copy a table to paste into a spreadsheet

Filters combine, and only cover watching shows unless you give a --status.

Needs a login (python3 mal_auth.py login) and ytmusicapi (see README.md). It only reads your list.

Theme names come from MAL. Songs are searched on YouTube Music, keeping only official audio
("Art Tracks", the uploads on "Artist - Topic" channels). TV-size cuts, instrumentals and
covers are skipped. A link marked "check" is a possible match to confirm yourself, with the reason.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

from mal_auth import API_URL, AuthError, get_access_token, request_json

# Text a spreadsheet would change: formulas, opening quotes, true/false, and anything made only of
# digits, symbols and date words, such as "March 9" or "100%"
DATE_WORDS = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
              r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
              r"|(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?")
UNSAFE_CELL = re.compile(
    rf"""[=+\-@'"]|(?:true|false)$|(?=.*\d)(?:[\d\W_年月日]|(?:{DATE_WORDS}|am|pm|st|nd|rd|th|e)(?![a-z]))+$""",
    re.I | re.S)

STATUSES = ("watching", "completed", "on_hold", "dropped", "plan_to_watch", "any")
FIELDS = "alternative_titles,opening_themes,ending_themes"
OFFICIAL_AUDIO = "MUSIC_VIDEO_TYPE_ATV"
MIN_SECONDS = 110  # TV-size cuts run about 90 seconds and aren't always labelled
WORKERS = 4
COLUMNS = ["Show", "Type", "Song", "Artist", "Episodes", "Link", "Note"]
LINK = COLUMNS.index("Link")
# On Windows (and WSL), clip.exe would garble Japanese or add a hidden character to the first cell
CLIPBOARDS = (
    ["powershell.exe", "-NoProfile", "-Command",
     "[Console]::InputEncoding = New-Object Text.UTF8Encoding $false; "
     "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
    ["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"])
THEME_PARTS = (r'^(?:#?\w{{1,4}}\s*[:;]\s*|#\w+\s+)?"(?P<title>.+?){quote}(?P<after>\s*\([^()]*\))?'
               r'(?:\s*,?\s*(?:composed |performed |sung )?by\s+(?P<artist>.+?))?'
               r'(?:\s*\((?P<episodes>[^()]*\beps?\b.*)\))?\s*$')
THEME = re.compile(THEME_PARTS.format(quote='"'), re.I)
UNCLOSED_THEME = re.compile(THEME_PARTS.format(quote='"?'), re.I)  # some entries lack the end quote
PARENS = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")
FEATURED = re.compile(r"[(\[]?\s*\b(?:feat|ft)\b\.?\s*(.+)", re.I)
SEPARATORS = re.compile(r"\s*(?:\b(?:feat|ft)\b\.?|\b(?:with|to|and)\b|[&,、×/;]|\sx\s)\s*", re.I)
ROMAJI = re.compile(r"(?:(?:[kgsztdnhbpmrjfwyv]|[kgnhbpmr]y|sh|ch|ts|kk|ss|tt|pp|ssh|tch)?[aiueo]|n)+")
SEASON_NUMBER = re.compile(r"第\s*[\d一二三四五六七八九十]+\s*(?:期|シーズン|クール|部)|\d+(?:st|nd|rd|th) season"
                           r"|season\s*\d+|\s\d+$", re.I)
TV_SIZE = re.compile(r"\btv\s*-?\s*(?:size|edit|ver)|tv\s*サイズ|short\s*(?:ver|size|edit)", re.I)
OTHER_VERSIONS = [re.compile(pattern, re.I) for pattern in (
    r"\binst(?:rumental)?\b|off\s*vocal", r"karaoke|カラオケ|原曲歌手|original by",
    r"\bcover(?:s|ed)?\b|カバー", r"(?<!love )\blive\b", r"remix", r"acoustic", r"\bpiano\b",
    r"\bguitar\b", r"orchestra", r"music box|オルゴール", r"nightcore|sped up|slowed", r"lo-?fi",
    r"\b8.?bit\b", r"(?:english|chinese|korean)\s*(?:ver|edit)")]
ALTERNATE = re.compile(r"\bver\b|version|バージョン|(?:movie|anime)\s*edit", re.I)  # may be the full song


def clean(text):
    text = unicodedata.normalize("NFKC", text or "")
    return text.translate(str.maketrans("‘’“”", "''\"\"")).strip()


def plain_letter(char):
    """Drop accents from Latin letters. Japanese voicing marks change the letter, so they stay."""
    base = unicodedata.normalize("NFD", char)[0]
    return base if base.isascii() else char


def key(text):
    """Reduce text to comparable letters, evening out common romanization differences."""
    text = "".join(plain_letter(char) for char in clean(text).casefold() if char.isalnum())
    for old, new in (("wo", "o"), ("ou", "o"), ("oo", "o"), ("uu", "u")):
        text = text.replace(old, new)
    return text


def title_key(title):
    return key(title) or "".join(clean(title).split())  # some titles are only symbols


def similar(first, second):
    return SequenceMatcher(None, first, second, autojunk=False).ratio()


def with_parens(text):
    """The text without its parentheses, then what was inside each pair."""
    text = clean(text)
    inside = [first or second for first, second in PARENS.findall(text)]
    return [part for part in (PARENS.sub(" ", text).strip(), *inside) if key(part)] or [text]


def is_latin(text):
    return key(text).isascii()


def parse_theme(text):
    match = THEME.match(clean(text)) or UNCLOSED_THEME.match(clean(text))
    if not match:
        return None
    return {"title": match["title"] + (match["after"] or ""), "artist": match["artist"],
            "episodes": match["episodes"]}


def title_score(theme_title, found_title):
    """1 for the same title, 0.85 to 1 for a similar one, otherwise 0."""
    found_title = FEATURED.sub("", clean(found_title))
    wanted = {title_key(title) for title in (theme_title, *with_parens(theme_title))} - {""}
    found = {title_key(form) for part in (found_title, *found_title.split(" - "))
             for form in (part, PARENS.sub(" ", part))} - {""}
    if wanted & found:
        return 1
    # Short titles and ones that differ by a number are too easily a different song
    scores = [similar(a, b) for a in wanted for b in found
              if min(len(a), len(b)) >= 6 and re.findall(r"\d+", a) == re.findall(r"\d+", b)]
    score = max(scores, default=0)
    return score if score >= 0.85 else 0


def is_romaji(text):
    plain = "".join(map(plain_letter, clean(text).casefold()))
    words = re.findall(r"[a-z]+", plain)
    return is_latin(text) and bool(words) and all(map(ROMAJI.fullmatch, words))


def uncomparable_title(theme_title, song, show):
    """Say why a different title could still be the same song, or return None."""
    found = clean(song["title"]).split(" - ")[0]
    if is_romaji(theme_title) and not is_latin(found):
        return "the title can't be compared"
    if (is_romaji(with_parens(theme_title)[0]) and is_latin(found) and not is_romaji(found)
            and names_show(song, show, "en")):
        return "the title may be a translation"
    return None


def artist_credits(text):
    """Split a credit into one set of names per artist, such as {"Emilia", "Rie Takahashi"}."""
    inside = []

    def hide(match):
        inside.append(match[1] or match[2] or "")
        return f" \0{len(inside) - 1}\0 "

    credits = []
    for part in SEPARATORS.split(PARENS.sub(hide, clean(text))):
        names = [re.sub("\0\\d+\0", " ", part)]
        for index in re.findall("\0(\\d+)\0", part):
            names += [inside[int(index)], *SEPARATORS.split(inside[int(index)])]
        names = {re.sub(r"^(?:the\s+|cv\b[:.]?\s*)", "", name.strip(), flags=re.I) for name in names}
        names = {name for name in names if key(name)}
        if names:
            credits.append(names)
    return credits


def compare_artist(wanted, found):
    """Return 2 for the same name, 1 for a similar one, otherwise 0."""
    a, b = key(wanted), key(found)
    flipped = key("".join(reversed(wanted.split())))  # given name first or family name first
    if b in (a, flipped):
        return 2
    if any(len(short) >= 4 and short in map(key, clean(long).split())
           for short, long in ((a, found), (b, wanted))):
        return 1
    if min(len(a), len(b)) < 6:
        return 0
    return int(a in b or b in a or max(similar(a, b), similar(flipped, b)) >= 0.8)


def artist_match(theme_artist, song):
    """Return (rank, problem). The rank is 0 for a different artist, and the problem is None for
    a full match."""
    unknown = 0.1, "the artist can't be compared"
    wanted = artist_credits(theme_artist or "")
    credited = [artist["name"] for artist in song.get("artists") or [] if artist.get("name")]
    featured = FEATURED.search(clean(song["title"]))
    if featured:
        credited.append(featured[1])
    found = {name for text in credited for names in artist_credits(text) for name in names}
    found.update(PARENS.sub(" ", clean(text)) for text in credited)  # names such as "A & B"
    found = {name for name in found if key(name)}
    if not wanted or not found:
        return unknown
    if any(compare_artist(PARENS.sub(" ", clean(theme_artist)), name) == 2 for name in found):
        return 1, None
    scores = [max(compare_artist(name, other) for name in names for other in found)
              for names in wanted]
    rank = sum(scores) / (2 * len(scores))
    if rank == 1:
        return 1, None
    if 0 in scores and rank:
        return rank, "only some of the artists match"
    if rank:
        return rank, "the artist's name is only similar"
    # A name in one script says nothing about a name in the other
    for names in wanted:
        scripts = {is_latin(name) for name in names}
        if len(scripts) == 1 and {is_latin(name) for name in found} - scripts:
            return unknown
    return 0, None


def album_name(song):
    album = song.get("album") or ""
    return clean(album if isinstance(album, str) else album.get("name"))


def names_show(song, show, language="ja"):
    """Whether the album credits the show, such as "TV Anime ... Ending Theme"."""
    title = clean((show.get("alternative_titles") or {}).get(language))
    title = key(SEASON_NUMBER.sub("", title))
    return len(title) >= 3 and title in key(album_name(song))


def version_labels(text):
    """How often each version label appears in one language's part of a title."""
    parts = clean(text).split(" - ")
    return [max(len(label.findall(part)) for part in parts) for label in OTHER_VERSIONS]


def seconds(song):
    if song.get("duration_seconds"):
        return song["duration_seconds"]
    total = 0
    for part in (song.get("duration") or "0").split(":"):
        total = total * 60 + int(part)
    return total


def judge(song, theme, show, top_result=False):
    """Return (rank, status, problem) for a search result or album track:

    "ok"      the full official audio
    "check"   possibly that, with the problem to look into
    "other"   the right song, but a TV-size cut, instrumental or music video
    None      a different song or artist
    """
    if not song.get("videoId"):
        return 0, None, None
    problems = []
    title = title_score(theme["title"], song["title"])
    artist, artist_problem = artist_match(theme["artist"], song)
    if not title and top_result and artist == 1:
        reason = uncomparable_title(theme["title"], song, show)
        if reason:
            title = 0.5
            problems.append(reason)
    if not title or not artist:
        return 0, None, None
    rank = title + artist
    extra_label = any(found > wanted for found, wanted in
                      zip(version_labels(song["title"]), version_labels(theme["title"])))
    if song.get("videoType") != OFFICIAL_AUDIO or extra_label or TV_SIZE.search(clean(song["title"])):
        return rank, "other" if title == 1 and artist >= 0.5 else None, None
    if 0.5 < title < 1:
        problems.append("the title is only similar")
    if artist_problem and not (artist == 0.1 and title == 1 and names_show(song, show)):
        problems.append(artist_problem)
    if ALTERNATE.search(clean(song["title"])) and not ALTERNATE.search(theme["title"]):
        problems.append("it's labelled as another version")
    if any(version_labels(album_name(song))) and not any(version_labels(theme["title"])):
        problems.append("the album may be another version")
    if 0 < seconds(song) < MIN_SECONDS:
        problems.append("it's short, so it may be a TV-size cut")
    if problems:
        return rank - len(problems), "check", "; ".join(problems)
    return rank, "ok", None


def queries(theme):
    title, artist = with_parens(theme["title"]), with_parens(theme["artist"])
    native = f"{title[-1]} {artist[-1]}"
    romanized = f"{title[0]} {artist[0]}"
    return list(dict.fromkeys(query.strip() for query in (native, romanized)))


def find_song(youtube, theme, show):
    """Return (song or None, status, problem), with the statuses from judge()."""
    found = {"ok": [], "check": [], "other": []}
    errors = []

    def attempt(request, *args, **kwargs):
        try:
            return request(*args, **kwargs)
        except Exception as error:  # ytmusicapi raises many types; keep what other requests find
            errors.append(error)
            return []

    def consider(songs, search=False):
        for position, song in enumerate(songs):
            rank, status, problem = judge(song, theme, show, search and position == 0)
            if status:
                found[status].append((rank, song, problem))

    def best(status):
        _, song, problem = max(found[status], key=lambda item: item[0])
        return song, status, problem

    for query in queries(theme):
        consider(attempt(youtube.search, query, filter="songs", limit=20), search=True)
        if found["ok"]:
            return best("ok")
    # Search can show a song's music video or TV-size cut in place of its official audio,
    # but the release's own playlist still has it
    albums = [song["album"].get("id") for _, song, _ in found["other"] + found["check"]
              if isinstance(song.get("album"), dict)]
    for query in queries(theme):
        albums += [album["browseId"] for album in attempt(youtube.search, query, filter="albums", limit=20)
                   if title_score(theme["title"], album["title"])
                   and artist_match(theme["artist"], album)[0]]
    for album in list(dict.fromkeys(filter(None, albums)))[:4]:
        release = attempt(youtube.get_album, album)
        if not release:
            continue
        try:
            tracks = youtube.get_playlist(release["audioPlaylistId"], limit=None)["tracks"]
        except Exception:  # some releases have no playlist, or one that doesn't open
            tracks = release["tracks"]
        consider({**song, "album": {"name": release["title"], "id": album}} for song in tracks)
        if found["ok"]:
            return best("ok")
    if found["check"]:
        return best("check")
    if errors:
        raise errors[0]
    return None, "other" if found["other"] else "missing", None


def season_filter(text):
    """Read "2026" or "fall 2026" as (year, season or None)."""
    match = re.fullmatch(r"(?:(winter|spring|summer|fall)\s+)?(\d{4})", text.strip().lower())
    if not match:
        raise argparse.ArgumentTypeError('use a year or a season, such as 2026 or "fall 2026"')
    return int(match[2]), match[1]


def score_filter(text):
    """Read "10" or "8-10" as (lowest, highest)."""
    match = re.fullmatch(r"(\d+)(?:-(\d+))?", text.strip())
    low, high = (int(match[1]), int(match[2] or match[1])) if match else (0, 0)
    if not 1 <= low <= high <= 10:
        raise argparse.ArgumentTypeError("use a score or range from 1 to 10, such as 10 or 8-10")
    return low, high


def matches(item, args):
    show = item["node"]
    if args.season:
        year, season = args.season
        start = show.get("start_season") or {}
        if start.get("year") != year or season not in (None, start.get("season")):
            return False
    if args.score and not args.score[0] <= item["list_status"]["score"] <= args.score[1]:
        return False
    if args.title:
        names = show.get("alternative_titles") or {}
        titles = [show["title"], names.get("en"), names.get("ja"), *(names.get("synonyms") or [])]
        if len(key(args.title)) < 3:  # too short to look for inside other words
            return any(key(args.title) in map(key, re.split(r"[\W_]+", title or "")) for title in titles)
        return any(key(args.title) in key(title) for title in titles)
    return True


def list_ids(args, token):
    """MAL ids of the shows on the user's list that fit the filters, last updated first."""
    query = {"sort": "list_updated_at", "limit": 1000, "nsfw": "true",
             "fields": "list_status,start_season,alternative_titles"}
    if args.status != "any":
        query["status"] = args.status
    url = f"{API_URL}/users/@me/animelist?{urllib.parse.urlencode(query)}"
    ids = []
    while url:
        page = request_json(url, token=token)
        ids += [item["node"]["id"] for item in page["data"] if matches(item, args)]
        url = (page.get("paging") or {}).get("next")
    return ids[:args.limit]


def get_shows(ids, token):
    """Return the shows, and an error message for each one that couldn't be fetched."""
    def fetch(show):
        for last_try in (False, True):
            try:
                return request_json(f"{API_URL}/anime/{show}?fields={FIELDS}", token=token)
            except (AuthError, OSError) as error:
                if last_try:
                    return f"MAL id {show}: {error}"
                time.sleep(1)

    # MAL leaves themes out of list results, so each show needs its own request
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(fetch, ids))
    return ([show for show in results if isinstance(show, dict)],
            [error for error in results if isinstance(error, str)])


def print_search(name, token):
    if len(name.strip()) < 3:
        sys.exit("MAL can't search for names under 3 characters. Use a longer form of the title, "
                 'such as "86 Eighty-Six" for "86".')
    query = urllib.parse.urlencode({"q": name, "limit": 10, "nsfw": "true",
                                    "fields": "alternative_titles,start_season,media_type"})
    for item in request_json(f"{API_URL}/anime?{query}", token=token)["data"]:
        show = item["node"]
        start = show.get("start_season") or {}
        when = f"{start.get('season', '')} {start.get('year', '')}".strip() or "no date"
        print(f"{show['id']}  {show_name(show)} ({show.get('media_type')}, {when})")


def show_name(show):
    return (show.get("alternative_titles") or {}).get("en") or show["title"]


def explain(result):
    """Return (link or "", note) for a search result."""
    song, status, problem = result
    if song:
        note = ""
        if status == "check":
            names = ", ".join(artist["name"] for artist in song.get("artists") or [])
            note = (f'check: listed as "{song["title"]}" by {names or "no artist"}, '
                    f'{song.get("duration") or "unknown length"}; {problem}')
        return f"https://www.youtube.com/watch?v={song['videoId']}", note
    if isinstance(status, Exception):
        return "", f"search failed ({type(status).__name__}: {str(status)[:80]})"
    if status == "other":
        return "", "no full official audio found, only a music video, TV-size cut or instrumental"
    return "", "no official audio found"


def describe(show, text, theme, result):
    def escape(value):
        return re.sub(r"([\[\]*_|])", r"\\\1", value)
    if not theme:
        return f"- **{escape(show_name(show))}**: couldn't read MAL's entry: {escape(text)}"
    label = f'"{theme["title"]}"' + (f' by {theme["artist"]}' if theme["artist"] else "")
    if theme["episodes"]:
        label += f' ({theme["episodes"]})'
    link, note = explain(result)
    outcome = f"{link} ({escape(note)})" if link and note else link or escape(note)
    return f"- **{escape(show_name(show))}**: {escape(label)}: {outcome}"


def table_row(kind, show, text, theme, result):
    if not theme:
        return [show_name(show), kind, text, "", "", "", "couldn't read MAL's entry"]
    return [show_name(show), kind, theme["title"], theme["artist"] or "", theme["episodes"] or "",
            *explain(result)]


def cell(value):
    """Keep text in one cell and as it is. Spreadsheets hide a leading apostrophe."""
    value = " ".join(value.split())
    return f"'{value}" if UNSAFE_CELL.match(value) else value


def clipboard_text(rows, mode):
    """Return the text to paste and how many rows it has, without the header."""
    if mode == "links":
        lines = list(dict.fromkeys(row[LINK] for row in rows if row[LINK]))
        return "\n".join(lines), len(lines)
    return "\n".join("\t".join(map(cell, row)) for row in [COLUMNS, *rows]), len(rows)


def find_clipboards():
    """Return the clipboard commands installed on this computer."""
    return [command for command in CLIPBOARDS if shutil.which(command[0])]


def copy_text(text, commands):
    """Copy with the first command that works. Return None, or the last error."""
    problem = None
    for command in commands:
        env = dict(os.environ)
        if command[0] == "pbcopy":  # it reads text using the locale, which may not be UTF-8
            env.pop("LC_ALL", None)
            env["LC_CTYPE"] = "UTF-8"
        # xclip stays running to serve the clipboard, so it mustn't hold this script's output open
        with tempfile.TemporaryFile() as errors:
            try:
                subprocess.run(command, input=text.encode(), check=True, timeout=30, env=env,
                               stdout=subprocess.DEVNULL, stderr=errors)
                return None
            except (OSError, subprocess.SubprocessError) as error:
                errors.seek(0)
                details = errors.read().decode(errors="replace").strip()
                reason = details.splitlines()[0] if details else type(error).__name__
                problem = f"{command[0]}: {reason}"
    return problem


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--status", choices=STATUSES, default="watching")
    parser.add_argument("--limit", type=int, help="only the most recently updated shows")
    parser.add_argument("--season", type=season_filter, help='when it premiered: 2026 or "fall 2026"')
    parser.add_argument("--score", type=score_filter, help="your score: 10 or 8-10")
    parser.add_argument("--title", help="part of the title, in any language MAL lists")
    parser.add_argument("--id", type=int, action="append", help="a MAL anime id, instead of your list")
    parser.add_argument("--find", metavar="NAME", help="only search MAL and print matching ids")
    parser.add_argument("--copy", nargs="?", const="links", choices=("links", "table"),
                        help="also copy the links (default) or a full table to the clipboard")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    if args.title is not None and not key(args.title):
        parser.error("--title needs some letters or numbers")
    if args.find:
        try:
            return print_search(args.find, get_access_token())
        except (AuthError, OSError) as error:
            sys.exit(f"Error: {error}")
    clipboards = find_clipboards() if args.copy else []
    if args.copy and not clipboards:
        sys.exit("--copy needs a clipboard command: powershell.exe, pbcopy, wl-copy or xclip.")
    try:
        from ytmusicapi import YTMusic
    except ImportError:
        sys.exit("ytmusicapi is missing. Set it up with:\n  python3 -m venv .venv && "
                 ".venv/bin/pip install -r requirements.txt\nthen run .venv/bin/python theme_songs.py")
    try:
        token = get_access_token()
        ids = args.id or list_ids(args, token)
        if not ids:
            sys.exit("No shows on your list match.")
        shows, errors = get_shows(ids, token)
        youtube = YTMusic()
    except (AuthError, OSError) as error:
        sys.exit(f"Error: {error}")

    def search(entry):
        show, _, theme = entry
        try:
            return find_song(youtube, theme, show) if theme else None
        except Exception as error:  # one failed search shouldn't lose the rest
            return None, error, None

    failed = False
    rows = []
    with ThreadPoolExecutor(WORKERS) as pool:
        for heading, field in (("Openings", "opening_themes"), ("Endings", "ending_themes")):
            entries = [(show, item["text"], parse_theme(item["text"]))
                       for show in shows for item in show.get(field) or []]
            print(f"## {heading}\n", flush=True)
            for entry, result in zip(entries, pool.map(search, entries)):
                failed |= bool(result) and isinstance(result[1], Exception)
                print(describe(*entry, result), flush=True)
                rows.append(table_row(heading[:-1], *entry, result))
            for show in shows:
                if not show.get(field):
                    print(f"- **{show_name(show)}**: none listed on MAL")
            print()
    if errors:
        print("## Shows that couldn't be loaded from MAL\n")
        print("\n".join(f"- {error}" for error in errors), flush=True)
    if args.copy:
        text, count = clipboard_text(rows, args.copy)
        what = "links" if args.copy == "links" else "table rows"
        if not count:
            print(f"No {what} to copy, so the clipboard is unchanged.", file=sys.stderr)
        else:
            problem = copy_text(text, clipboards)
            if problem:
                sys.exit(f"Couldn't copy to the clipboard ({problem})")
            print(f"Copied {count} {what} to the clipboard.", file=sys.stderr)
    if failed or errors:
        sys.exit("Some searches failed. Run it again to retry them.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
