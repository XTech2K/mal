"""Offline tests for theme_songs.py. Run with: python3 -m unittest"""
import argparse
import subprocess
import sys
import unittest
from unittest import mock

import theme_songs as ts


def song(title, *artists, duration="4:00", album=None, kind=ts.OFFICIAL_AUDIO, video="id"):
    return {"videoId": video, "title": title, "artists": [{"name": name} for name in artists],
            "duration": duration, "videoType": kind, "album": album and {"name": album, "id": album}}


def status(theme, found, ja="", top=False):
    return ts.judge(found, ts.parse_theme(theme), {"alternative_titles": {"ja": ja}}, top)[1]


class FakeYouTube:
    def __init__(self, songs=(), albums=(), releases=None, playlists=None):
        self.songs, self.albums = songs, albums
        self.releases, self.playlists = releases or {}, playlists or {}

    def search(self, query, filter, limit):
        result = self.songs if filter == "songs" else self.albums
        if isinstance(result, Exception):
            raise result
        return list(result)

    def get_album(self, album):
        if isinstance(self.releases[album], Exception):
            raise self.releases[album]
        return self.releases[album]

    def get_playlist(self, playlist, limit):
        return {"tracks": self.playlists[playlist]}


class ParseTest(unittest.TestCase):
    def check(self, text, title, artist, episodes=None):
        self.assertEqual(ts.parse_theme(text), {"title": title, "artist": artist, "episodes": episodes})

    def test_formats(self):
        self.check('"SPIN" by Kroi (eps 2-)', "SPIN", "Kroi", "eps 2-")
        self.check('#1: "Yuusha (勇者)" by YOASOBI (eps 1-16)', "Yuusha (勇者)", "YOASOBI", "eps 1-16")
        self.check('R1: "Bakuchi Dancer (バクチ・ダンサー)" by DOES (eps 1-9)',
                   "Bakuchi Dancer (バクチ・ダンサー)", "DOES", "eps 1-9")
        self.check('2: "Darling in the Night" by Beta', "Darling in the Night", "Beta")
        self.check('"Kigeki (喜劇)"by Gen Hoshino (星野源) (eps 2-?)', "Kigeki (喜劇)", "Gen Hoshino (星野源)", "eps 2-?")
        self.check('#01: "R★O★C★K★S", by Hound Dog (eps 1-25)', "R★O★C★K★S", "Hound Dog", "eps 1-25")
        self.check('#B: "Happy End" By Faylan', "Happy End", "Faylan")
        self.check('#3: “STRAIGHT BET” by MYTH & ROID (ep 7)', "STRAIGHT BET", "MYTH & ROID", "ep 7")
        self.check('"Foo" by Bar (TV: eps 2-3; BD: eps 1-3)', "Foo", "Bar", "TV: eps 2-3; BD: eps 1-3")
        self.check('#04: "Kyomu no Hana" (虚無の華) by kukui', "Kyomu no Hana (虚無の華)", "kukui")
        self.check('"A "B" C" by D', 'A "B" C', "D")
        self.check('"Stand by Me" by Foo', "Stand by Me", "Foo")
        self.check('"No Artist"', "No Artist", None)
        self.check('#7: "Tsuki (月) by Ai (CV: Kotori) (ep 11)', "Tsuki (月)", "Ai (CV: Kotori)", "ep 11")


class JudgeTest(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(status('"Long Live" by Foo', song("Long Live", "Foo")), "ok")
        for title in ("Long Live (Instrumental)", "Long Live (Live)", "Long Live (TV size)"):
            self.assertEqual(status('"Long Live" by Foo', song(title, "Foo")), "other", title)
        self.assertEqual(status('"Idol (TV size)" by YOASOBI', song("Idol (TV size)", "YOASOBI")), "other")
        self.assertEqual(status('"Idol (TV size)" by YOASOBI', song("Idol", "YOASOBI")), "ok")
        self.assertEqual(status('"Nandemonaiya" by RADWIMPS', song("Nandemonaiya - movie ver.", "RADWIMPS")), "check")
        self.assertEqual(status('"Foo" by Bar', song("Foo", "Bar", kind="MUSIC_VIDEO_TYPE_OMV")), "other")

    def test_album_versions(self):
        for album in ("unravel (Instrumental)", "LIVE TOUR 2020 (Live)"):
            self.assertEqual(status('"unravel" by TK', song("unravel", "TK", album=album)), "check")
        self.assertEqual(status('"Snow halation" by Foo', song("Snow halation", "Foo", album="Love Live! Best")), "ok")

    def test_length(self):
        self.assertEqual(status('"Foo" by Bar', song("Foo", "Bar", duration="1:40")), "check")

    def test_titles(self):
        self.assertIsNone(status('"Preserved Roses 1" by Foo', song("Preserved Roses 2", "Foo")))
        self.assertIsNone(status('"Rain" by Foo', song("Train", "Foo")))
        self.assertEqual(status('"Kiseijijitsu" by Foo', song("Kiseijijitu", "Foo")), "check")
        for ours, theirs in (("Shōnen", "Shounen"), ("Yūki", "Yuuki"), ("Café", "Cafe"), ("!!!", "!!!"), ("♪", "♪")):
            self.assertEqual(status(f'"{ours}" by Foo', song(theirs, "Foo")), "ok", ours)
        self.assertIsNone(status('"!!!" by Foo', song("♪", "Foo")))
        self.assertNotEqual(ts.key("が"), ts.key("か"))

    def test_title_in_other_script(self):
        shura = song("修羅 - Pandemonium", "DOES")
        self.assertEqual(status('"Shura" by DOES', shura, top=True), "check")
        self.assertIsNone(status('"Shura" by DOES', shura))
        self.assertIsNone(status('"Fight Together" by DOES', shura, top=True))
        self.assertIsNone(status('"Shura (阿修羅)" by DOES', shura, top=True))

    def test_translated_title(self):
        show = {"alternative_titles": {"ja": "君の名は。", "en": "Your Name."}}
        theme = ts.parse_theme('"Yume Tourou (夢灯籠)" by RADWIMPS')
        for album, expected in (("Your Name.", "check"), ("Other", None)):
            found = song("Dream lantern", "RADWIMPS", album=album)
            self.assertEqual(ts.judge(found, theme, show, True)[1], expected)

    def test_artists(self):
        beats = '"My Soul, Your Beats!" by LiSA'
        self.assertEqual(status(beats, song("My Soul, Your Beats!", "LiSA")), "ok")
        self.assertIsNone(status(beats, song("My Soul, Your Beats!", "Lia")))
        self.assertEqual(status(beats, song("My Soul, Your Beats!", "Lisa Loeb")), "check")
        self.assertEqual(status('"Sono Mirai" by Jisoku 36km (時速36km)', song("Sono Mirai", "36km/h")), "check")
        for theme, *found in (
                ("Yuugo Kanno (菅野祐悟)", "Yugo Kanno"), ("Akari Nanawo (ナナヲアカリ)", "NANAOAKARI"),
                ("MYTH & ROID feat. TK (Ling) (凛)", "MYTH & ROID ", "TK"), ("The Seatbelts", "SEATBELTS"),
                ("Emilia (CV: Rie Takahashi)", "Rie Takahashi"), ("Tackey & Tsubasa", "Tackey & Tsubasa")):
            self.assertEqual(status(f'"Foo" by {theme}', song("Foo", *found)), "ok", theme)
        self.assertEqual(status('"Foo" by Ringo Coisio', song("Foo", "Koishio Ringo")), "check")

    def test_partial_and_uncomparable_artists(self):
        self.assertEqual(status('"Foo" by MAN WITH A MISSION & milet', song("Foo", "milet")), "check")
        self.assertEqual(status('"Foo" by MAN WITH A MISSION & milet',
                                song("Foo", "MAN WITH A MISSION", "milet")), "ok")
        self.assertEqual(status('"Foo" by Yoko Takahashi', song("Foo", "高橋洋子", "Rei")), "check")
        self.assertEqual(status('"Foo"', song("Foo", "Bar")), "check")
        self.assertIsNone(status('"Foo" by Yoko (洋子)', song("Foo", "別人", "Rei")))

    def test_album_names_show(self):
        found = song("Foo", "高橋洋子", album="TVアニメ「呪術廻戦」OP")
        self.assertEqual(status('"Foo" by Yoko Takahashi', found, "呪術廻戦 第2期"), "ok")
        found = song("Foo", "高橋洋子", album="Other THE ANIMATION Soundtrack")
        self.assertEqual(status('"Foo" by Yoko Takahashi', found, "ペルソナ5 the Animation"), "check")


class FindTest(unittest.TestCase):
    theme = ts.parse_theme('"Foo" by Yoko Takahashi')

    def find(self, youtube, theme=None):
        return ts.find_song(youtube, theme or self.theme, {})

    def test_audio_hidden_behind_video(self):
        youtube = FakeYouTube([song("Foo (TV size)", "Yoko Takahashi", album="A")],
                              releases={"A": {"title": "A", "audioPlaylistId": "P", "tracks": []}},
                              playlists={"P": [song("Foo", "Yoko Takahashi", video="full")]})
        self.assertEqual(self.find(youtube)[0]["videoId"], "full")

    def test_release_without_playlist_and_artist_in_other_script(self):
        track = {**song("Foo", "高橋洋子"), "album": "A"}  # get_album() gives plain album names
        youtube = FakeYouTube(albums=[{"browseId": "A", "title": "Foo", "artists": [{"name": "高橋洋子"}]}],
                              releases={"A": {"title": "Foo", "audioPlaylistId": None, "tracks": [track]}})
        self.assertEqual(self.find(youtube)[1], "check")

    def test_errors(self):
        check = song("Foo", "高橋洋子", album="A")
        youtube = FakeYouTube([check], releases={"A": RuntimeError("404")})
        self.assertEqual(self.find(youtube)[1], "check")
        with self.assertRaises(RuntimeError):
            self.find(FakeYouTube(RuntimeError("down")))
        self.assertEqual(self.find(FakeYouTube())[1], "missing")

    def test_symbol_title(self):
        self.assertEqual(self.find(FakeYouTube([song("!!!", "Foo")]), ts.parse_theme('"!!!" by Foo'))[1], "ok")


class CopyTest(unittest.TestCase):
    show = {"title": "Show"}

    def row(self, theme, result):
        return ts.table_row("Opening", self.show, theme, ts.parse_theme(theme), result)

    def test_links_and_table(self):
        found = (song("Foo", "Bar", video="a"), "ok", None)
        check = (song("Fooo", "Bar", video="b"), "check", "why")
        rows = [self.row('"Foo (ふう)" by Bar (ep 1)', found), self.row('"Foo" by Bar (ep 2)', found),
                self.row('"Foo" by Bar', check), self.row('"Foo" by Bar', (None, "missing", None)),
                self.row("unreadable", None)]
        link = "https://www.youtube.com/watch?v="
        self.assertEqual(ts.clipboard_text(rows, "links"), (f"{link}a\n{link}b", 2))
        text, count = ts.clipboard_text(rows, "table")
        lines = [line.split("\t") for line in text.split("\n")]
        self.assertEqual(count, 5)
        self.assertEqual({len(line) for line in lines}, {len(ts.COLUMNS)})
        self.assertEqual(lines[1], ["Show", "Opening", "Foo (ふう)", "Bar", "ep 1", f"{link}a", ""])
        self.assertIn("check", lines[3][-1])
        self.assertEqual(lines[4][-2:], ["", "no official audio found"])

    def test_nothing_found(self):
        self.assertEqual(ts.clipboard_text([self.row('"Foo" by Bar', (None, "missing", None))], "links"), ("", 0))

    def test_cells(self):
        for text in ("=LOVE", "+1", "1/3", "86", "March 9", "9 mar 2026", "Sept. 1st", "1,000", "100%", "$5", "1e5",
                     "9:00 PM", "True", "FALSE", "3月9日", '"Bungaku Shoujo" Movie', '"Foo by', "'Tis"):
            self.assertEqual(ts.cell(text), "'" + text)
        for text in ("7co", "eps 1-2", "", "March", "Marching 9", "True Love", "D-51", "The 1", "May I 9", "!!!",
                     "https://www.youtube.com/watch?v=1", "8 Beat Story", "Monday"):
            self.assertEqual(ts.cell(text), text)
        self.assertEqual(ts.cell("a\tb\nc"), "a b c")

    def test_clipboard_fallback(self):
        fail, work = ["sh", "-c", "echo no display >&2; exit 1"], ["sh", "-c", "cat"]
        self.assertIsNone(ts.copy_text("x", [fail, work]))
        self.assertEqual(ts.copy_text("x", [fail]), "sh: no display")
        self.assertIn("no-such-command", ts.copy_text("x", [["no-such-command"]]))

    def test_background_clipboard_does_not_hold_output(self):
        code = ("import theme_songs as ts; "
                "print(ts.copy_text('x', [['sh', '-c', 'cat >/dev/null; sleep 5 &']]))")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=4,
                              cwd=ts.__file__.rpartition("/")[0])
        self.assertEqual(done.stdout, "None\n", done.stderr)

    def test_pbcopy_locale(self):
        with mock.patch.dict(ts.os.environ, {"LC_ALL": "C"}), mock.patch.object(ts.subprocess, "run") as run:
            ts.copy_text("ふう", [["pbcopy"]])
        env = run.call_args.kwargs["env"]
        self.assertEqual((env.get("LC_ALL"), env["LC_CTYPE"]), (None, "UTF-8"))


class ListTest(unittest.TestCase):
    def test_one_failed_show(self):
        def request(url, token):
            if "/2?" in url:
                raise ts.AuthError("HTTP 404")
            return {"title": "ok"}
        with mock.patch.object(ts, "request_json", request), mock.patch.object(ts.time, "sleep"):
            shows, errors = ts.get_shows([1, 2, 3], "token")
        self.assertEqual((len(shows), len(errors)), (2, 1))

    def test_short_names(self):
        with self.assertRaises(SystemExit):
            ts.print_search("86", "token")
        args = argparse.Namespace(season=None, score=None, title="K")
        self.assertTrue(ts.matches({"node": {"title": "K"}}, args))
        self.assertFalse(ts.matches({"node": {"title": "Kanon"}}, args))

    def test_filters(self):
        self.assertEqual(ts.season_filter("Fall 2026"), (2026, "fall"))
        self.assertEqual(ts.score_filter("8-10"), (8, 10))
        for text in ("0", "11", "9-8", "x"):
            with self.assertRaises(argparse.ArgumentTypeError):
                ts.score_filter(text)


if __name__ == "__main__":
    unittest.main()
