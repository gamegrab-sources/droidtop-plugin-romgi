"""romgi-lib: romgi's game catalog, as a library with no UI, no network and no downloader of its own.

It reads romgi's published game index (a gzip of an SQLite database, built by romgi's `db/` pipeline and published
at https://raw.githubusercontent.com/caprado/romgi/main/db) and answers what the index says: its version, its
platforms and regions, a search, and one game with its download links. The caller fetches the files (a droidtop
plugin through droidtop's `net.download`) and hands them in as streams, so the library runs anywhere Python's
standard library does: OniiDroid's contained CPython, a desktop plugin host, a test.

The API is specified in docs/romgi-lib-api.md; anything that uses this module compares against that spec before
changing it (mytop-project/tracker#634, #1025). The queries are those of romgi's own app
(lib/services/rom_database_service.dart), so both read the same index the same way.

Standard library only.
"""
import datetime
import gzip
import json
import os
import re
import shutil
import sqlite3
from urllib.parse import quote, urlsplit

API_VERSION = "1.0.0"

INDEX_BASE_URL = "https://raw.githubusercontent.com/caprado/romgi/main/db"
INDEX_FILE = "romdb.db"
INDEX_GZ_URL = INDEX_BASE_URL + "/" + INDEX_FILE + ".gz"
VERSION_URL = INDEX_BASE_URL + "/version.json"
VERSION_FILE = "version.json"


class CatalogError(Exception):
    """The index is missing, unreadable or not the shape this library reads."""


# ================================================================ models


class Platform:
    def __init__(self, id, brand, name):
        self.id = id
        self.brand = brand
        self.name = name


class Region:
    def __init__(self, id, name):
        self.id = id
        self.name = name


class DownloadLink:
    """One download of a game as the index lists it."""

    def __init__(self, name="", type="Game", format="", url="", filename="", host="", size=0, size_str="",
                 source_url="", source_id=None, requires_auth=False, torrent_infohash=None, torrent_file_index=None,
                 torrent_file_path=None):
        self.name = name
        self.type = type
        self.format = format
        self.url = url
        self.filename = filename
        self.host = host
        self.size = size
        self.size_str = size_str
        self.source_url = source_url
        self.source_id = source_id
        self.requires_auth = requires_auth
        self.torrent_infohash = torrent_infohash
        self.torrent_file_index = torrent_file_index
        self.torrent_file_path = torrent_file_path

    @property
    def is_torrent(self):
        return self.torrent_infohash is not None


class RomEntry:
    """One game. A search result carries no links; `Catalog.entry` does."""

    def __init__(self, slug, title, platform, rom_id=None, boxart_url=None, ra_game_id=None, ra_num_achievements=None,
                 regions=(), links=()):
        self.slug = slug
        self.title = title
        self.platform = platform
        self.rom_id = rom_id
        self.boxart_url = boxart_url
        self.ra_game_id = ra_game_id
        self.ra_num_achievements = ra_num_achievements
        self.regions = list(regions)
        self.links = list(links)


class IndexVersion:
    """The index's version.json, as published beside the index."""

    def __init__(self, version, generated_at, size, uncompressed_size, entries, links, platforms, schema_version=1,
                 min_app_version=None, sources=None):
        self.version = version
        self.generated_at = generated_at
        self.size = size
        self.uncompressed_size = uncompressed_size
        self.entries = entries
        self.links = links
        self.platforms = platforms
        self.schema_version = schema_version
        self.min_app_version = min_app_version
        self.sources = sources

    @staticmethod
    def parse(text):
        """version.json's text (romgi's app may have kept it JSON-encoded twice); CatalogError when unreadable."""
        try:
            data = json.loads(text)
            if isinstance(data, str):
                data = json.loads(data)
            generated = data["generated_at"]
            when = datetime.datetime.fromisoformat(generated.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=datetime.timezone.utc)
            ints = {k: data[k] for k in ("size", "uncompressed_size", "entries", "links", "platforms")}
            if any(not isinstance(v, int) or isinstance(v, bool) for v in ints.values()):
                raise ValueError("counts")
            return IndexVersion(
                version=str(data["version"]),
                generated_at=when,
                schema_version=data.get("schema_version") or 1,
                min_app_version=data.get("min_app_version"),
                sources=data.get("sources"),
                **ints,
            )
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise CatalogError("The game index's version file is unreadable") from e


# ================================================================ the catalog


class Catalog:
    """The index kept in `folder`: `romdb.db` and its `version.json`."""

    def __init__(self, folder):
        self.folder = folder

    @property
    def path(self):
        return os.path.join(self.folder, INDEX_FILE)

    @property
    def version_path(self):
        return os.path.join(self.folder, VERSION_FILE)

    def _connect(self):
        if not os.path.isfile(self.path):
            raise CatalogError("The game index is not downloaded")
        return _open_read_only(self.path)

    def ready(self):
        """Whether the index is there and readable. One that is there but unreadable is deleted, as romgi's app does."""
        if not os.path.isfile(self.path):
            return False
        try:
            with _closing(self._connect()) as db:
                _check_tables(db)
            return True
        except sqlite3.Error:
            self.delete()
            return False

    def delete(self):
        for path in (self.path, self.version_path, self.path + ".part"):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass

    def version(self):
        """The kept version.json, or None."""
        try:
            with open(self.version_path, encoding="utf-8") as f:
                return IndexVersion.parse(f.read())
        except (OSError, CatalogError):
            return None

    def install(self, gz_stream, version_text):
        """Unpacks a downloaded `romdb.db.gz` stream into the folder and keeps `version_text` beside it. The old index
        stays until the new one has been read back; CatalogError when the download is not a readable index."""
        IndexVersion.parse(version_text)
        os.makedirs(self.folder, exist_ok=True)
        part = self.path + ".part"
        try:
            with gzip.GzipFile(fileobj=gz_stream, mode="rb") as unpacked, open(part, "wb") as out:
                shutil.copyfileobj(unpacked, out, 1024 * 1024)
            try:
                with _closing(_open_read_only(part)) as db:
                    _check_tables(db)
            except sqlite3.Error as e:
                raise CatalogError("The downloaded game index is not readable") from e
            os.replace(part, self.path)
        except (OSError, EOFError, gzip.BadGzipFile) as e:
            raise CatalogError("The downloaded game index could not be unpacked") from e
        finally:
            if os.path.exists(part):
                os.remove(part)
        with open(self.version_path, "w", encoding="utf-8") as f:
            f.write(version_text)

    def platforms(self):
        with _closing(self._connect()) as db:
            return [Platform(r[0], r[1], r[2]) for r in db.execute("SELECT id, brand, name FROM platforms ORDER BY brand, name")]

    def regions(self):
        with _closing(self._connect()) as db:
            return [Region(r[0], r[1]) for r in db.execute("SELECT id, name FROM regions")]

    def search(self, query=None, platforms=None, regions=None, max_results=100, page=1):
        """Games whose title has every word of `query` (any case), on `platforms` and in `regions`, by title.
        Returns (entries without links, has_more)."""
        with _closing(self._connect()) as db:
            ra = _has_ra_columns(db)
            sql = ("SELECT DISTINCT e.slug, e.rom_id, e.title, e.platform, e.boxart_url%s,"
                   " GROUP_CONCAT(DISTINCT r.name) AS region_names"
                   " FROM entries e LEFT JOIN regions_entries re ON re.entry = e.slug"
                   " LEFT JOIN regions r ON r.id = re.region" % (", e.ra_game_id, e.ra_num_achievements" if ra else ""))
            conditions, params = [], []
            if query:
                for word in re.split(r"\s+", query.lower()):
                    cleaned = re.sub(r"[^\w\d]", "", word, flags=re.A)
                    if cleaned:
                        conditions.append("LOWER(e.title) LIKE ?")
                        params.append("%" + cleaned + "%")
            if platforms:
                conditions.append("e.platform IN (%s)" % ",".join("?" * len(platforms)))
                params.extend(platforms)
            if regions:
                conditions.append("re.region IN (%s)" % ",".join("?" * len(regions)))
                params.extend(regions)
            if conditions:
                sql += " WHERE " + " AND ".join(conditions)
            sql += " GROUP BY e.slug ORDER BY e.title LIMIT ? OFFSET ?"
            params.extend([max_results + 1, (page - 1) * max_results])
            rows = db.execute(sql, params).fetchall()
        has_more = len(rows) > max_results
        entries = []
        for row in rows[:max_results]:
            names = row[-1]
            entries.append(RomEntry(
                slug=row[0], rom_id=row[1], title=row[2], platform=row[3], boxart_url=row[4],
                ra_game_id=row[5] if ra else None, ra_num_achievements=row[6] if ra else None,
                regions=names.split(",") if names else [],
            ))
        return entries, has_more

    def entry(self, slug):
        """One game with its regions and links, or None."""
        with _closing(self._connect()) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM entries WHERE slug = ?", (slug,)).fetchone()
            if row is None:
                return None
            ra = "ra_game_id" in row.keys()
            regions = [r[0] for r in db.execute(
                "SELECT r.name FROM regions r JOIN regions_entries re ON re.region = r.id WHERE re.entry = ?", (slug,))]
            links = []
            for l in db.execute("SELECT * FROM links WHERE entry = ?", (slug,)):
                k = l.keys()

                def col(name, default=None):
                    return l[name] if name in k and l[name] is not None else default

                links.append(DownloadLink(
                    name=col("name", ""), type=col("type", "Game"), format=col("format", ""), url=col("url", ""),
                    filename=col("filename", ""), host=col("host", ""), size=col("size", 0),
                    size_str=col("size_str", ""), source_url=col("source_url", ""), source_id=col("source_id"),
                    requires_auth=col("requires_auth", 0) != 0, torrent_infohash=col("torrent_infohash"),
                    torrent_file_index=col("torrent_file_index"), torrent_file_path=col("torrent_file_path"),
                ))
            return RomEntry(
                slug=row["slug"], rom_id=row["rom_id"], title=row["title"], platform=row["platform"],
                boxart_url=row["boxart_url"], ra_game_id=row["ra_game_id"] if ra else None,
                ra_num_achievements=row["ra_num_achievements"] if ra else None, regions=regions, links=links,
            )


def is_direct_http_link(link):
    """A link fetched as one plain HTTP(S) file: no torrent and nothing that needs an account."""
    if link.is_torrent or link.requires_auth:
        return False
    try:
        parts = urlsplit(link.url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def direct_links(entry):
    """The entry's direct links, in index order."""
    return [link for link in entry.links if is_direct_http_link(link)]


def _open_read_only(path):
    return sqlite3.connect("file:%s?mode=ro" % quote(path), uri=True, check_same_thread=False)


def _check_tables(db):
    """The tables this library reads. The full-text table is not one of them: a Python built without SQLite's FTS
    still reads the index, because searches match titles with LIKE, as romgi's app does."""
    for table in ("entries", "platforms", "regions", "regions_entries", "links"):
        db.execute("SELECT * FROM %s LIMIT 1" % table).fetchall()


def _has_ra_columns(db):
    return any(r[1] == "ra_game_id" for r in db.execute("PRAGMA table_info(entries)"))


class _closing:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        self.db.close()
        return False
