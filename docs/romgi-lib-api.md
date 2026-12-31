# romgi-lib API, version 1.0.0

romgi-lib (`src/romgi_lib.py`) is romgi's game catalog as a library: it reads romgi's published game index and
answers what the index says. It has no UI, no network and no downloader. The caller fetches the files and hands them
in. Anything that uses it compares against this spec before changing it, and a change that breaks it raises the major
version in `API_VERSION` and here (mytop-project/tracker#634, #1025). Standard library only (Python 3.10 or newer).

## Constants

| Name | Value |
|---|---|
| `API_VERSION` | `"1.0.0"` |
| `INDEX_BASE_URL` | `https://raw.githubusercontent.com/caprado/romgi/main/db` |
| `INDEX_GZ_URL` | `INDEX_BASE_URL + "/romdb.db.gz"`: the index, an SQLite database, gzip-compressed |
| `VERSION_URL` | `INDEX_BASE_URL + "/version.json"`: the index's version file |
| `INDEX_FILE`, `VERSION_FILE` | `"romdb.db"`, `"version.json"`: the names kept in the catalog's folder |

## Errors

`CatalogError(Exception)`: the index is missing, unreadable or not the shape this library reads. SQLite errors from a
query on a ready catalog pass through as `sqlite3.Error`.

## Models

- `Platform(id, brand, name)`, `Region(id, name)`.
- `DownloadLink(name, type, format, url, filename, host, size, size_str, source_url, source_id, requires_auth,
  torrent_infohash, torrent_file_index, torrent_file_path)`, with `is_torrent` (a torrent infohash is set).
- `RomEntry(slug, title, platform, rom_id, boxart_url, ra_game_id, ra_num_achievements, regions, links)`. A search
  result has `links == []`; `Catalog.entry` fills them.
- `IndexVersion(version, generated_at, size, uncompressed_size, entries, links, platforms, schema_version,
  min_app_version, sources)`. `IndexVersion.parse(text)` reads version.json (also when it was JSON-encoded twice, as
  romgi's app can keep it); `generated_at` is a timezone-aware UTC `datetime`; raises `CatalogError`.

## `Catalog(folder)`

The index kept in `folder` (`romdb.db` and `version.json`). Every query opens the database read-only and closes it
again, so a catalog is safe to use from several threads.

| Call | Answer |
|---|---|
| `ready()` | `True` when the index is there and its tables read. An index that is there but unreadable is deleted and `False` is answered, as romgi's app does. The full-text table is not required: searches match titles with `LIKE`, so a Python whose SQLite lacks FTS still reads the index. |
| `version()` | the kept `IndexVersion`, or `None` |
| `install(gz_stream, version_text)` | unpacks a downloaded `romdb.db.gz` (a binary stream) into the folder and keeps `version_text` as version.json. The new index is read back before it replaces the old one; on any failure the old index stays and `CatalogError` is raised. |
| `delete()` | removes the index, its version file and any half-written copy |
| `platforms()` | `[Platform]` by brand, then name |
| `regions()` | `[Region]` |
| `search(query=None, platforms=None, regions=None, max_results=100, page=1)` | `(entries, has_more)`: games whose title contains every word of `query` (letters, digits and `_` of each word, any case), on any of `platforms` and in any of `regions` (ids), by title, `max_results` per page. Words are bound as SQL values. |
| `entry(slug)` | one `RomEntry` with its regions and links, or `None` |

## Functions

- `is_direct_http_link(link)`: an `http`/`https` link with a host, not a torrent and not one that needs an account.
- `direct_links(entry)`: `entry.links` filtered by `is_direct_http_link`, in index order.

## Not in this version

Internet Archive sign-in, source health, debrid resolution and the platform-to-system mapping named in #634 are not
here yet; nothing that uses the library needs them today.
