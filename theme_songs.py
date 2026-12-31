#!/usr/bin/env python3
"""Find the full official audio on YouTube for the themes of shows on your MyAnimeList.

  .venv/bin/python theme_songs.py                               shows you're watching
  .venv/bin/python theme_songs.py --status completed --limit 5  the 5 most recently updated completed shows
  .venv/bin/python theme_songs.py --status any --season "fall 2026" --score 8-10
  .venv/bin/python theme_songs.py --status any --title frieren  shows on your list by title
  .venv/bin/python theme_songs.py --find "cowboy bebop"         look up MAL ids for any show
  .venv/bin/python theme_songs.py --id 52991                    any show by its MAL id (repeatable)

Filters combine, and only cover watching shows unless you give a --status.

Needs a login (python3 mal_auth.py login) and ytmusicapi (see README.md). It only reads your list.

Theme names come from MAL. Songs are searched on YouTube Music, keeping only official audio
("Art Tracks", the uploads on "Artist - Topic" channels). TV-size cuts, instrumentals and
covers are skipped. A link marked "check" is a likely match to confirm yourself: its artist
couldn't be compared, or it's labelled as another version.
"""
import argparse
import re
import sys
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

from mal_auth import API_URL, AuthError, get_access_token, request_json

STATUSES = ("watching", "completed", "on_hold", "dropped", "plan_to_watch", "any")
FIELDS = "alternative_titles,opening_themes,ending_themes"
OFFICIAL_AUDIO = "MUSIC_VIDEO_TYPE_ATV"
MIN_SECONDS = 110  # TV-size cuts run about 90 seconds and aren't always labelled
WORKERS = 4
THEME = re.compile(r'^(?:#\w+:?\s*)?"(?P<title>.+)"(?:\s+by\s+(?P<artist>.+?))?'
                   r'(?:\s*\((?P<episodes>eps?\b[^()]*)\))?\s*$')
PARENS = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")
FEATURED = re.compile(r"[(\[]?\s*\b(?:feat|ft)\b\.?\s*(.+)", re.I)
ALTERNATE = re.compile(r"\bver\b|version|バージョン", re.I)  # may still be the full song
OTHER_VERSION = re.compile(
    r"tv\s*-?\s*(?:size|edit|ver|サイズ)|short\s*(?:ver|size|edit)|\binst(?:rumental)?\b|off\s*vocal"
    r"|karaoke|カラオケ|\bcover(?:s|ed)?\b|カバー|\blive\b|remix|acoustic|\bpiano\b|\bguitar\b|orchestra"
    r"|原曲歌手|original by|music box|オルゴール|nightcore|sped up|slowed|lo-?fi|\b8.?bit\b"
    r"|(?:english|chinese|korean|movie|anime)\s*(?:ver|edit)", re.I)


def clean(text):
    text = unicodedata.normalize("NFKC", text or "")
    return text.translate(str.maketrans("‘’“”", "''\"\"")).strip()


def key(text):
    """Reduce text to comparable letters, evening out common romanization differences."""
    text = "".join(char for char in clean(text).casefold() if char.isalnum())
    for old, new in (("wo", "o"), ("ou", "o"), ("oo", "o"), ("uu", "u")):
        text = text.replace(old, new)
    return text


def similar(first, second):
    return SequenceMatcher(None, first, second, autojunk=False).ratio()


def with_parens(text):
    """The text without its parentheses, then what was inside each pair."""
    text = clean(text)
    inside = [first or second for first, second in PARENS.findall(text)]
    return [part for part in (PARENS.sub(" ", text).strip(), *inside) if key(part)]


def is_latin(text):
    return all(ord(char) < 0x250 for char in key(text))


def parse_theme(text):
    match = THEME.match(clean(text))
    return match.groupdict() if match else None


def title_score(theme_title, found_title):
    found_title = FEATURED.sub("", clean(found_title))
    wanted = {key(theme_title), *map(key, with_parens(theme_title))}
    found = set()
    for part in (found_title, *found_title.split(" - ")):
        found.update((key(part), key(PARENS.sub(" ", part))))
    # Parentheses can hold a translation, but "(TV size)" and the like never match a title
    score = max((similar(a, b) for a in wanted for b in found if a and b), default=0)
    return score if score >= 0.85 else 0


def artist_names(artist):
    names = []
    for part in with_parens(artist):
        for name in re.split(r"\s*(?:\bfeat\.?|\bft\.?|\bCV[:.]?\s|\bCV:|&|,|、|×|/|\bto\b)\s*", part):
            if key(name) and key(name) != "cv":
                names.append(re.sub(r"^the\s+", "", name.strip(), flags=re.I))
    return names


def same_artist(wanted, found):
    a, b = key(wanted), key(found)
    if a == b:
        return True
    if min(len(a), len(b)) >= 4 and (a in b or b in a):
        return True
    flipped = key("".join(reversed(wanted.split())))  # given name first or family name first
    return len(a) >= 4 and max(similar(a, b), similar(flipped, b)) >= 0.8


def artist_score(theme_artist, song):
    """Share of MAL's artist names found on the song, or None if the scripts can't be compared."""
    wanted = artist_names(theme_artist)
    found = [name for artist in song.get("artists") or [] for name in artist_names(artist["name"])]
    featured = FEATURED.search(clean(song["title"]))
    if featured:
        found += artist_names(featured[1])
    if not wanted or not found:
        return None
    matched = sum(any(same_artist(name, other) for other in found) for name in wanted)
    if matched:
        return matched / len(wanted)
    if {is_latin(name) for name in wanted}.isdisjoint({is_latin(name) for name in found}):
        return None
    return 0


def names_show(song, show):
    """Whether the album credits the show, such as "TV Anime ... Ending Theme"."""
    album = clean((song.get("album") or {}).get("name"))
    japanese = key((show.get("alternative_titles") or {}).get("ja"))
    match = SequenceMatcher(None, japanese, key(album), autojunk=False).find_longest_match()
    return match.size >= 6 and not OTHER_VERSION.search(album)


def seconds(song):
    if song.get("duration_seconds"):
        return song["duration_seconds"]
    total = 0
    for part in (song.get("duration") or "0").split(":"):
        total = total * 60 + int(part)
    return total


def judge(song, theme, show):
    """Return (rank, status) for a search result or album track:

    "ok"      the full official audio
    "check"   probably that, but the artist or version is uncertain
    "other"   the right song, but a TV-size cut, instrumental or music video
    None      a different song or artist
    """
    title = title_score(theme["title"], song["title"])
    artist = artist_score(theme["artist"] or "", song)
    if not song.get("videoId") or not title or artist == 0:
        return 0, None
    rank = title + (artist or 0)
    unlike_theme = [pattern for pattern in (OTHER_VERSION, ALTERNATE)
                    if pattern.search(clean(song["title"])) and not pattern.search(theme["title"])]
    if (song.get("videoType") != OFFICIAL_AUDIO or OTHER_VERSION in unlike_theme
            or 0 < seconds(song) < MIN_SECONDS):
        return rank, "other" if artist else None
    if unlike_theme or (artist is None and not names_show(song, show)):
        return rank, "check"
    return rank, "ok"


def queries(theme):
    title, artist = with_parens(theme["title"]), with_parens(theme["artist"] or "")
    native = f"{title[-1]} {artist[-1] if artist else ''}"
    romanized = f"{title[0]} {artist[0] if artist else ''}"
    return list(dict.fromkeys(query.strip() for query in (native, romanized)))


def find_song(youtube, theme, show):
    """Return (song or None, status), with the statuses from judge()."""
    found = {"ok": [], "check": [], "other": []}

    def consider(songs):
        for song in songs:
            rank, status = judge(song, theme, show)
            if status:
                found[status].append((rank, song))

    def best(status):
        return max(found[status], key=lambda item: item[0])[1], status

    for query in queries(theme):
        consider(youtube.search(query, filter="songs", limit=20))
        if found["ok"]:
            return best("ok")
    # Search can show a song's music video or TV-size cut in place of its official audio,
    # but the release's own playlist still has it
    albums = [(song.get("album") or {}).get("id") for _, song in found["check"] + found["other"]]
    for query in queries(theme):
        albums += [album["browseId"] for album in youtube.search(query, filter="albums", limit=20)
                   if title_score(theme["title"], album["title"])
                   and artist_score(theme["artist"] or "", album)]
    for album in list(dict.fromkeys(filter(None, albums)))[:4]:
        release = youtube.get_album(album)
        try:
            consider(youtube.get_playlist(release["audioPlaylistId"], limit=None)["tracks"])
        except (AttributeError, KeyError, TypeError):  # no playlist, or it does not open
            consider(release["tracks"])
        if found["ok"]:
            return best("ok")
    if found["check"]:
        return best("check")
    return None, "other" if found["other"] else "missing"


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
    # MAL leaves themes out of list results, so each show needs its own request
    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(
            lambda show: request_json(f"{API_URL}/anime/{show}?fields={FIELDS}", token=token), ids))


def print_search(name, token):
    query = urllib.parse.urlencode({"q": name, "limit": 10, "nsfw": "true",
                                    "fields": "alternative_titles,start_season,media_type"})
    for item in request_json(f"{API_URL}/anime?{query}", token=token)["data"]:
        show = item["node"]
        start = show.get("start_season") or {}
        when = f"{start.get('season', '')} {start.get('year', '')}".strip() or "no date"
        print(f"{show['id']}  {show_name(show)} ({show.get('media_type')}, {when})")


def show_name(show):
    return (show.get("alternative_titles") or {}).get("en") or show["title"]


def describe(show, text, theme, result):
    def escape(value):
        return re.sub(r"([\[\]*_|])", r"\\\1", value)
    if not theme:
        return f"- **{escape(show_name(show))}**: couldn't read MAL's entry: {escape(text)}"
    label = f'"{theme["title"]}"' + (f' by {theme["artist"]}' if theme["artist"] else "")
    if theme["episodes"]:
        label += f' ({theme["episodes"]})'
    song, status = result
    if song:
        outcome = f"https://www.youtube.com/watch?v={song['videoId']}"
        if status == "check":
            names = ", ".join(artist["name"] for artist in song.get("artists") or [])
            outcome += f' (check: listed as "{escape(song["title"])}" by {escape(names) or "no artist"})'
    elif isinstance(status, Exception):
        outcome = f"search failed ({type(status).__name__}: {str(status)[:80]})"
    elif status == "other":
        outcome = "no full official audio found, only a music video, TV-size cut or instrumental"
    else:
        outcome = "no official audio found"
    return f"- **{escape(show_name(show))}**: {escape(label)}: {outcome}"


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
        shows = get_shows(ids, token)
        youtube = YTMusic()
    except (AuthError, OSError) as error:
        sys.exit(f"Error: {error}")

    def search(entry):
        show, _, theme = entry
        try:
            return find_song(youtube, theme, show) if theme else None
        except Exception as error:  # one failed search shouldn't lose the rest
            return None, error

    failed = False
    with ThreadPoolExecutor(WORKERS) as pool:
        for heading, field in (("Openings", "opening_themes"), ("Endings", "ending_themes")):
            entries = [(show, item["text"], parse_theme(item["text"]))
                       for show in shows for item in show.get(field) or []]
            print(f"## {heading}\n")
            for entry, result in zip(entries, pool.map(search, entries)):
                failed |= bool(result) and isinstance(result[1], Exception)
                print(describe(*entry, result))
            for show in shows:
                if not show.get(field):
                    print(f"- **{show_name(show)}**: none listed on MAL")
            print()
    if failed:
        sys.exit("Some searches failed. Run it again to retry them.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
