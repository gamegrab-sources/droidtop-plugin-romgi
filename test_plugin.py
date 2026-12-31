"""romgi-bio's tests: the Dart logic suite (test/droidtop_plugin_logic_test.dart up to 1.3.0) ported case for case,
romgi-lib against a small index built here with romgi's schema, and the plugin's calls and jobs end to end with
droidtop's side in memory. The last case loads the built plugin.py (after ./build.sh).

    python3 test_plugin.py
"""
import datetime
import gzip
import importlib.util
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "common"))
sys.path.insert(0, os.path.join(HERE, "src"))

import plugin as p  # noqa: E402
import romgi_lib as lib  # noqa: E402

DESCRIPTOR_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
UTC = datetime.timezone.utc


def link(url="https://example.org/files/game.zip", filename="game.zip", size=0, requires_auth=False, infohash=None,
         name="Mirror", host="example.org", size_str=""):
    return lib.DownloadLink(name=name, type="Game", format="zip", url=url, filename=filename, host=host, size=size,
                            size_str=size_str, source_url="", requires_auth=requires_auth, torrent_infohash=infohash)


def entry(links, title="Some Game (USA)"):
    return lib.RomEntry(slug="some-game-usa", title=title, platform="snes", regions=["USA"], links=links)


def items_of(view):
    return view["sections"][0]["items"]


def item(view, id):
    return next(i for i in items_of(view) if i["id"] == id)


# ---------------------------------------------------------------- a small index with romgi's schema (db/database/db_manager.py)

VERSION = {"version": "20261227", "generated_at": "2026-12-27T05:24:12Z", "schema_version": 4, "min_app_version": "1.2.0",
           "size": 1, "uncompressed_size": 300 * 1024 * 1024, "entries": 241118, "links": 3, "platforms": 2, "sources": 1}


def build_index(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE platforms (id TEXT PRIMARY KEY, brand TEXT, name TEXT);
        CREATE TABLE entries (slug TEXT PRIMARY KEY, rom_id TEXT, search_key TEXT, title TEXT, platform TEXT,
                              boxart_url TEXT, ra_game_id INTEGER, ra_num_achievements INTEGER);
        CREATE VIRTUAL TABLE entries_fts USING fts4(search_key, content='entries', tokenize=unicode61);
        CREATE TABLE regions (id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE regions_entries (entry TEXT, region TEXT);
        CREATE TABLE links (entry TEXT, name TEXT, type TEXT, format TEXT, url TEXT, filename TEXT, host TEXT,
                            size INTEGER, size_str TEXT, source_url TEXT, source_id TEXT,
                            requires_auth INTEGER NOT NULL DEFAULT 0, torrent_infohash TEXT,
                            torrent_file_index INTEGER, torrent_file_path TEXT);
        INSERT INTO platforms VALUES ('snes', 'Nintendo', 'SNES'), ('gb', 'Nintendo', 'Game Boy');
        INSERT INTO regions VALUES ('usa', 'USA'), ('eu', 'Europe');
        INSERT INTO entries VALUES ('super-metroid-usa', 'r1', 'super metroid', 'Super Metroid (USA)', 'snes', NULL, 7, 40),
                                   ('super-mario-world-eu', 'r2', 'super mario world', 'Super Mario World (Europe)', 'snes', NULL, NULL, NULL),
                                   ('tetris-usa', 'r3', 'tetris', 'Tetris (USA)', 'gb', NULL, NULL, NULL);
        INSERT INTO entries_fts(docid, search_key) SELECT rowid, search_key FROM entries;
        INSERT INTO regions_entries VALUES ('super-metroid-usa', 'usa'), ('super-mario-world-eu', 'eu'), ('tetris-usa', 'usa');
        INSERT INTO links (entry, name, type, format, url, filename, host, size, size_str, source_url, requires_auth, torrent_infohash)
        VALUES ('super-metroid-usa', 'No-Intro', 'Game', 'zip', 'https://myrient.erista.me/files/sm.zip', 'Super Metroid (USA).zip', 'myrient.erista.me', 3000000, '2.9 MB', '', 0, NULL),
               ('super-metroid-usa', 'Torrent', 'Game', 'zip', 'magnet:?xt=urn:btih:abc', 'sm.zip', '', 0, '', '', 0, 'abc'),
               ('super-metroid-usa', 'Archive', 'Game', 'zip', 'https://archive.org/download/x/sm.zip', 'sm.zip', 'archive.org', 0, '', '', 1, NULL);
    """)
    db.commit()
    db.close()


def index_gz():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "romdb.db")
        build_index(path)
        with open(path, "rb") as f:
            return gzip.compress(f.read())


class FakeHost:
    """droidtop's side in memory: net.request and net.download by URL, its jobs, and the plugin's data files."""

    def __init__(self, tmp):
        self.tmp = tmp
        self.web = {}  # url -> (status, body text or bytes)
        self.files = {}
        self.calls = []
        self.download_fails = False
        self.polls = 0

    def __call__(self, api, op, args, version):
        self.calls.append((api, op))
        key = api + " " + op
        if key == "net request":
            status, body = self.web.get(args["url"], (404, ""))
            return {"ok": True, "data": {"status": status, "url": args["url"], "body": body}}
        if key == "net download":
            status, body = self.web.get(args["url"], (404, b""))
            if status != 200 or self.download_fails:
                return {"ok": True, "data": {"jobId": "fail"}}
            self.files[args["name"]] = body
            return {"ok": True, "data": {"jobId": "d1"}}
        if key == "job get_status":
            self.polls += 1
            if args["jobId"] == "fail":
                return {"ok": True, "data": {"done": True, "ok": False, "message": "HTTP 404"}}
            if self.polls == 1:
                return {"ok": True, "data": {"done": False, "percent": 40}}
            return {"ok": True, "data": {"done": True, "ok": True}}
        if key == "job cancel":
            return {"ok": True, "data": {}}
        if key == "data delete":
            self.files.pop(args["name"], None)
            return {"ok": True, "data": {"deleted": True}}
        return {"ok": False, "error": {"code": "UNSUPPORTED", "message": key}}

    def open_file(self, api, op, args, version):
        if (api, op) != ("data", "open") or args["name"] not in self.files:
            return {"ok": False, "error": {"code": "NOT_FOUND", "message": "no file"}}
        path = os.path.join(self.tmp, "open-" + args["name"])
        with open(path, "wb") as f:
            f.write(self.files[args["name"]])
        return {"ok": True, "data": {}, "fd": os.open(path, os.O_RDONLY)}


NOW = datetime.datetime(2026, 12, 30, 5, 24, 12, tzinfo=UTC)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.folder = os.path.join(self.tmp, "config")
        self.host = FakeHost(self.tmp)
        self.host.web[lib.VERSION_URL] = (200, json.dumps(VERSION))
        self.host.web[lib.INDEX_GZ_URL] = (200, index_gz())
        self.plugin = p.RomgiPlugin(self.host, self.host.open_file, self.folder, now=lambda: NOW, sleep=lambda s: None)
        self.reports = []

    def tearDown(self):
        self._tmp.cleanup()

    def download(self):
        return self.plugin.job("j1", "ui.facets", "downloadIndex", {}, lambda pct, status: self.reports.append((pct, status)))

    def call(self, point, op, args=None):
        return self.plugin.handle({"contract": 3, "point": point, "op": op, "args": args or {}})


# ---------------------------------------------------------------- the Dart logic suite


class AcquireFileName(unittest.TestCase):
    def test_folds_title_keeps_extension(self):
        name = p.acquire_file_name("Some Game (USA)", "Some Game (USA).zip")
        self.assertEqual(name, "Some_Game_USA.zip")
        self.assertTrue(DESCRIPTOR_NAME.fullmatch(name))

    def test_no_separator_no_path(self):
        for title in ("../../etc/passwd", "  !!Game", "///", ""):
            name = p.acquire_file_name(title, "x.7z")
            self.assertTrue(DESCRIPTOR_NAME.fullmatch(name), name)
            self.assertNotIn("/", name)

    def test_hostile_or_oversized_extension(self):
        self.assertEqual(p.acquire_file_name("Game", "file.tar.gz"), "Game.gz")
        self.assertEqual(p.acquire_file_name("Game", "file.zip/../x"), "Game.x")
        self.assertEqual(p.acquire_file_name("Game", "file.averyveryverylongextension"), "Game")
        self.assertEqual(p.acquire_file_name("Game", "file."), "Game")


class DirectLinks(unittest.TestCase):
    def test_http_counts_others_do_not(self):
        self.assertTrue(lib.is_direct_http_link(link()))
        self.assertTrue(lib.is_direct_http_link(link(url="http://example.org/a.zip")))
        self.assertFalse(lib.is_direct_http_link(link(infohash="abc")))
        self.assertFalse(lib.is_direct_http_link(link(requires_auth=True)))
        self.assertFalse(lib.is_direct_http_link(link(url="ftp://example.org/a.zip")))
        self.assertFalse(lib.is_direct_http_link(link(url="not a url")))


class AcquireDownload(unittest.TestCase):
    def test_url_headers_and_name(self):
        d = p.acquire_download(entry([]), link())
        self.assertEqual(d["url"], "https://example.org/files/game.zip")
        self.assertIn("User-Agent", d["headers"])
        self.assertEqual(d["fileName"], "Some_Game_USA.zip")
        self.assertNotIn("size", d)

    def test_size_cap(self):
        self.assertEqual(p.acquire_download(entry([]), link(size=1000))["size"], 1000 + 1048576)
        self.assertEqual(p.acquire_download(entry([]), link(size=100 * 1048576))["size"], 110 * 1048576)

    def test_myrient_referer(self):
        d = p.acquire_download(entry([]), link(url="https://myrient.erista.me/files/a.zip"))
        self.assertEqual(d["headers"]["Referer"], "https://myrient.erista.me/")
        self.assertEqual(d["headers"]["Origin"], "https://myrient.erista.me")

    def test_other_hosts_no_referer(self):
        self.assertNotIn("Referer", p.acquire_download(entry([]), link())["headers"])


class Views(unittest.TestCase):
    def test_form_preselects_known_system(self):
        platforms = [lib.Platform("snes", "Nintendo", "SNES"), lib.Platform("gb", "Nintendo", "Game Boy")]
        regions = [lib.Region("usa", "USA")]
        known = p.source_form("snes", platforms, regions)
        self.assertEqual(item(known, "platform")["value"], "snes")
        self.assertEqual(len(item(known, "platform")["options"]), 3)
        self.assertEqual(item(known, "region")["value"], "")
        unknown = p.source_form("dreamcast", platforms, regions)
        self.assertEqual(item(unknown, "platform")["value"], "")
        self.assertEqual(item(unknown, "query")["type"], "text")

    def test_search_result_by_slug(self):
        result = p.search_result(entry([link(), link(infohash="abc")]))
        self.assertEqual(result["ref"], {"slug": "some-game-usa"})
        self.assertEqual(result["badges"], ["1 download"])
        self.assertEqual(result["id"], "some-game-usa")
        self.assertLess(len(json.dumps(result)), 1024)

    def test_detail_offers_direct_and_counts_rest(self):
        v = p.detail_view(entry([link(name="A", size_str="1 MB"), link(infohash="abc"), link(requires_auth=True)]))
        pick = item(v, "link")
        self.assertEqual(len(pick["options"]), 1)
        self.assertEqual(pick["value"], "0")
        button = item(v, "acquire")
        self.assertEqual(button["action"]["kind"], "job")
        self.assertEqual(button["action"]["op"], "acquire")
        self.assertEqual(button["action"]["args"], {"ref": {"slug": "some-game-usa"}})
        self.assertEqual(item(v, "skipped")["value"], "2 torrent or sign-in sources")

    def test_detail_torrent_only(self):
        v = p.detail_view(entry([link(infohash="abc")]))
        self.assertFalse(any(i["id"] == "acquire" for i in items_of(v)))
        self.assertTrue(any(i["id"] == "none" for i in items_of(v)))

    def test_index_facets(self):
        now = datetime.datetime(2026, 10, 23, 12, tzinfo=UTC)
        for ready in (True, False):
            for target in (p.QUICK_MENU_TARGET, p.SETTINGS_TARGET):
                facets = p.index_facets(target=target, index_ready=ready, entries=241118 if ready else None,
                                        generated_at=datetime.datetime(2026, 10, 20, 12, tzinfo=UTC) if ready else None,
                                        size_bytes=300 * 1024 * 1024 if ready else None, now=now)["facets"]
                index = next(f for f in facets if f["id"] == "index")
                self.assertEqual(index["kind"], "status")
                self.assertEqual(index["state"], "ok" if ready else "off")
                self.assertEqual(index["value"], "241,118 games · updated 3 days ago" if ready else "Not downloaded. Search needs it")
                download = next(f for f in facets if f["id"] == "download-index")
                self.assertEqual(download["call"], {"op": "downloadIndex", "kind": "job"})
                self.assertTrue(all(target in f["targets"] for f in facets))
                delete = [f for f in facets if f["id"] == "delete-index"]
                self.assertEqual(bool(delete), ready and target == p.SETTINGS_TARGET)
                if delete:
                    self.assertEqual(delete[0]["confirm"], "danger")
                    self.assertEqual(delete[0]["sub"], "Frees 300 MB. Search needs it downloaded again")

    def test_ages(self):
        now = datetime.datetime(2026, 10, 23, 12, tzinfo=UTC)
        self.assertEqual(p.ago(now - datetime.timedelta(seconds=30), now), "just now")
        self.assertEqual(p.ago(now - datetime.timedelta(minutes=20), now), "20 minutes ago")
        self.assertEqual(p.ago(now - datetime.timedelta(hours=5), now), "5 hours ago")
        self.assertEqual(p.ago(now - datetime.timedelta(hours=30), now), "yesterday")


class Replies(unittest.TestCase):
    def test_shapes(self):
        self.assertEqual(p.reply_ok({"a": 1}), {"ok": True, "data": {"a": 1}})
        self.assertEqual(p.reply_error("FAILED", "no"), {"ok": False, "error": {"code": "FAILED", "message": "no"}})


# ---------------------------------------------------------------- romgi-lib


class Library(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.catalog = lib.Catalog(os.path.join(self._tmp.name, "config"))
        self.catalog.install(io.BytesIO(index_gz()), json.dumps(VERSION))

    def tearDown(self):
        self._tmp.cleanup()

    def test_ready_and_version(self):
        self.assertTrue(self.catalog.ready())
        v = self.catalog.version()
        self.assertEqual(v.entries, 241118)
        self.assertEqual(v.generated_at, datetime.datetime(2026, 12, 27, 5, 24, 12, tzinfo=UTC))
        self.assertEqual(lib.IndexVersion.parse(json.dumps(json.dumps(VERSION))).version, "20261227")

    def test_platforms_and_regions(self):
        self.assertEqual([x.id for x in self.catalog.platforms()], ["gb", "snes"])
        self.assertEqual({x.id for x in self.catalog.regions()}, {"usa", "eu"})

    def test_search(self):
        entries, more = self.catalog.search(query="super")
        self.assertEqual([e.slug for e in entries], ["super-mario-world-eu", "super-metroid-usa"])
        self.assertFalse(more)
        self.assertEqual(entries[1].regions, ["USA"])
        self.assertEqual(entries[1].ra_game_id, 7)
        self.assertEqual(entries[1].links, [])
        self.assertEqual([e.slug for e in self.catalog.search(query="SUPER  metroid!")[0]], ["super-metroid-usa"])
        self.assertEqual([e.slug for e in self.catalog.search(platforms=["gb"])[0]], ["tetris-usa"])
        self.assertEqual([e.slug for e in self.catalog.search(query="super", regions=["eu"])[0]], ["super-mario-world-eu"])
        entries, more = self.catalog.search(max_results=2)
        self.assertEqual(len(entries), 2)
        self.assertTrue(more)

    def test_search_words_are_values_not_sql(self):
        self.assertEqual(self.catalog.search(query="' OR 1=1 --")[0], [])

    def test_entry(self):
        e = self.catalog.entry("super-metroid-usa")
        self.assertEqual(e.title, "Super Metroid (USA)")
        self.assertEqual(e.regions, ["USA"])
        self.assertEqual([l.name for l in e.links], ["No-Intro", "Torrent", "Archive"])
        self.assertTrue(e.links[1].is_torrent)
        self.assertTrue(e.links[2].requires_auth)
        self.assertEqual(e.links[0].size, 3000000)
        self.assertEqual([l.name for l in lib.direct_links(e)], ["No-Intro"])
        self.assertIsNone(self.catalog.entry("missing"))

    def test_bad_download_keeps_the_old_index(self):
        with self.assertRaises(lib.CatalogError):
            self.catalog.install(io.BytesIO(b"not gzip"), json.dumps(VERSION))
        with self.assertRaises(lib.CatalogError):
            self.catalog.install(io.BytesIO(gzip.compress(b"not sqlite")), json.dumps(VERSION))
        self.assertTrue(self.catalog.ready())
        self.assertFalse(os.path.exists(self.catalog.path + ".part"))

    def test_corrupt_index_is_deleted(self):
        with open(self.catalog.path, "wb") as f:
            f.write(b"garbage")
        self.assertFalse(self.catalog.ready())
        self.assertFalse(os.path.exists(self.catalog.path))
        self.assertIsNone(self.catalog.version())

    def test_delete(self):
        self.catalog.delete()
        self.assertFalse(self.catalog.ready())


# ---------------------------------------------------------------- the plugin end to end


class Plugin(Base):
    def test_before_the_index(self):
        facets = self.call("ui.facets", "get", {"target": "quickmenu"})["data"]["facets"]
        self.assertEqual(facets[0]["state"], "off")
        self.assertEqual(self.call("library.sources", "form")["error"]["message"], p.INDEX_MISSING)
        self.assertEqual(self.call("library.sources", "search", {"query": "x"})["error"]["code"], "FAILED")

    def test_download_index_then_search_detail_and_acquire(self):
        result = self.download()
        self.assertEqual(result, {"ok": True, "values": {"message": "Game index downloaded"}})
        self.assertIn((40, "Downloading game index"), self.reports)
        self.assertNotIn(p.INDEX_DOWNLOAD_NAME, self.host.files, "the download is deleted after unpacking")
        facets = self.call("ui.facets", "get", {"target": "settings.page"})["data"]["facets"]
        self.assertEqual(facets[0]["value"], "241,118 games · updated 3 days ago")
        self.assertEqual([f["id"] for f in facets], ["index", "download-index", "delete-index"])

        form = self.call("library.sources", "form", {"context": {"system": {"id": "snes"}}})["data"]
        self.assertEqual(item(form, "platform")["value"], "snes")
        # The default form searches the system it was opened from; an empty platform is all of them.
        found = self.call("library.sources", "search", {"query": "super", "context": {"system": {"id": "gb"}}})
        self.assertEqual(found["data"]["results"], [])
        found = self.call("library.sources", "search", {"values": {"query": "super", "platform": ""}})["data"]["results"]
        self.assertEqual([r["id"] for r in found], ["super-mario-world-eu", "super-metroid-usa"])

        detail = self.call("library.sources", "detail", {"ref": {"slug": "super-metroid-usa"}})["data"]
        self.assertEqual(item(detail, "skipped")["value"], "2 torrent or sign-in sources")
        self.assertEqual(self.call("library.sources", "detail", {"ref": {"slug": "nope"}})["error"]["code"], "NOT_FOUND")

        acquired = self.plugin.job("j2", "library.sources", "acquire", {"ref": {"slug": "super-metroid-usa"}, "values": {"link": "0"}}, None)
        self.assertIs(acquired["ok"], True)
        descriptor = json.loads(acquired["values"]["download"])
        self.assertEqual(descriptor["url"], "https://myrient.erista.me/files/sm.zip")
        self.assertEqual(descriptor["fileName"], "Super_Metroid_USA.zip")
        self.assertEqual(descriptor["headers"]["Referer"], "https://myrient.erista.me/")
        self.assertEqual(acquired["values"]["message"], "Queued Super Metroid (USA)")
        self.assertEqual(self.plugin.job("j3", "library.sources", "acquire", {"ref": {"slug": "super-metroid-usa"}, "values": {"link": "5"}}, None),
                         {"ok": False, "error": "Pick a download source first"})

        self.assertEqual(self.call("ui.facets", "deleteIndex")["data"], {"message": "Game index deleted"})
        self.assertEqual(self.call("ui.facets", "get", {"target": "quickmenu"})["data"]["facets"][0]["state"], "off")

    def test_failed_download_keeps_nothing(self):
        self.host.download_fails = True
        self.assertEqual(self.download()["error"], "The game index could not be downloaded. Check your connection.")
        self.assertFalse(lib.Catalog(self.folder).ready())

    def test_unreadable_download(self):
        self.host.web[lib.INDEX_GZ_URL] = (200, b"<html>rate limited</html>")
        self.assertIs(self.download()["ok"], False)
        self.assertNotIn(p.INDEX_DOWNLOAD_NAME, self.host.files)

    def test_cancel(self):
        self.plugin.cancel("j1")
        self.assertEqual(self.download(), {"ok": False, "error": "Cancelled"})
        self.assertIn(("job", "cancel"), self.host.calls)

    def test_no_config_folder(self):
        plugin = p.RomgiPlugin(self.host, self.host.open_file, None)
        self.assertEqual(plugin.job("j", "ui.facets", "downloadIndex", {}, lambda *a: None), {"ok": False, "error": p.NO_FOLDER})
        self.assertEqual(plugin.handle({"point": "ui.facets", "op": "get", "args": {"target": "quickmenu"}})["data"]["facets"][0]["state"], "off")

    def test_unsupported(self):
        self.assertEqual(self.call("library.updates", "check")["error"]["code"], "UNSUPPORTED")
        self.assertEqual(self.call("library.sources", "acquire")["error"]["message"], "Acquiring runs as a job")


class BuiltBundle(unittest.TestCase):
    """build/plugin.py loads with both modules embedded and answers through droidtop.host."""

    def test_built_plugin(self):
        path = os.path.join(HERE, "build", "plugin.py")
        if not os.path.exists(path):
            self.skipTest("run ./build.sh first")
        calls = []
        droidtop = types.ModuleType("droidtop")
        droidtop.host = types.ModuleType("droidtop.host")
        droidtop.host.call = lambda api, op, args=None, version=1: calls.append((api, op)) or {"ok": True, "data": {}}
        droidtop.host.open = lambda api, op, args=None, version=1: {"ok": False}
        saved = {k: sys.modules.get(k) for k in ("droidtop", "droidtop.host")}
        sys.modules["droidtop"], sys.modules["droidtop.host"] = droidtop, droidtop.host
        env = os.environ.get("XDG_CONFIG_HOME")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["XDG_CONFIG_HOME"] = tmp
                spec = importlib.util.spec_from_file_location("built_romgi", path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                reply = json.loads(module.handle(json.dumps({"point": "ui.facets", "op": "get", "args": {"target": "quickmenu"}})))
                self.assertEqual(reply["data"]["facets"][0]["state"], "off")
                self.assertEqual(module.cancel_job("x"), "{}")
        finally:
            if env is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = env
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v


if __name__ == "__main__":
    unittest.main(verbosity=1)
