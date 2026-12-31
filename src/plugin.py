"""romgi-bio for droidtop: a python-kind plugin on contract 3 (droidtop docs/plugin-api.md 1.3, 1.10, 3 A2).

Search romgi's game index and hand droidtop the file to download into its own library folders. The plugin draws
nothing: the index's state and its download, update and delete are facets droidtop draws in the Quick Menu and on
the plugin's settings page, and Get games uses the plugin's search form, results and detail page. droidtop downloads
each game file itself (the acquire reply's `download`), so the plugin never writes a game file.

The catalog itself (the index's files, its search and its games) is romgi-lib, embedded by build.sh
(src/romgi_lib.py, specified in docs/romgi-lib-api.md). Up to 1.3.0 this plugin was a `flutter_embed` bundle that
carried romgi's whole Flutter app; that app and its own screen are retired here (mytop-project/tracker#634, #1025).

Standard library only, plus the gamegrab-sources shared module for the host call.
"""
import datetime
import json
import os
import re
import threading
import time
from urllib.parse import urlsplit

import gamegrab as gg  # embedded by build.sh
import romgi_lib  # embedded by build.sh

HostError = gg.HostError

# At most this many results are asked of the local index per search (droidtop shows at most 200).
MAX_SEARCH_RESULTS = 50
QUICK_MENU_TARGET = "quickmenu"
SETTINGS_TARGET = "settings.page"
INDEX_DOWNLOAD_NAME = "romdb.db.gz"
INDEX_MISSING = ("The game index is not downloaded yet. Download it from romgi-bio in the Quick Menu or on its "
                 "Settings page.")
NO_FOLDER = "This droidtop has no place to keep the game index. Update droidtop, then download the index again."

# Headers romgi's own downloader sends: several hosts throttle or refuse a non-browser agent.
_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36",
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
}


def reply_ok(data):
    return {"ok": True, "data": data}


def reply_error(code, message):
    return {"ok": False, "error": {"code": code, "message": message}}


# ================================================================ views and descriptors


def acquire_file_name(title, source_file_name):
    """A file name droidtop accepts in a download descriptor (`[A-Za-z0-9][A-Za-z0-9._-]*`): the title with every
    other character folded to `_`, plus the source file's extension."""
    dot = source_file_name.rfind(".")
    extension = source_file_name[dot:] if dot > 0 else ""
    extension = re.sub(r"[^A-Za-z0-9.]", "", extension)
    if len(extension) > 12 or extension == ".":
        extension = ""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", title)
    stem = re.sub(r"^[^A-Za-z0-9]+", "", stem)
    stem = re.sub(r"_+$", "", stem)
    stem = stem[:120] or "download"
    return stem + extension


def acquire_download(entry, link):
    """The acquire reply's `download`: droidtop downloads `link` itself and places the file. `size` is a cap, with 10%
    headroom (at least 1 MiB) over the index's figure, which is not always exact."""
    headers = dict(_BROWSER_HEADERS)
    if urlsplit(link.url).hostname == "myrient.erista.me":
        # The Referer and Origin romgi sends to avoid throttling.
        headers["Referer"] = "https://myrient.erista.me/"
        headers["Origin"] = "https://myrient.erista.me"
    descriptor = {"url": link.url, "headers": headers, "fileName": acquire_file_name(entry.title, link.filename)}
    if link.size > 0:
        headroom = link.size // 10
        descriptor["size"] = link.size + (1048576 if headroom < 1048576 else headroom)
    return descriptor


def view(title, items, subtitle=None):
    return {"view": 1, "title": title, "subtitle": subtitle, "sections": [{"id": "main", "items": items}]}


def ago(then, now):
    """How long ago `then` was, in a few plain words."""
    seconds = (now - then).total_seconds()
    minutes, hours, days = int(seconds // 60), int(seconds // 3600), int(seconds // 86400)
    if minutes < 2:
        return "just now"
    if hours < 1:
        return "%d minutes ago" % minutes
    if hours < 2:
        return "an hour ago"
    if days < 1:
        return "%d hours ago" % hours
    if days < 2:
        return "yesterday"
    return "%d days ago" % days


def index_facets(target, index_ready, entries=None, generated_at=None, size_bytes=None, now=None):
    """romgi's facets for `target`: the index's state, the job that downloads or updates it, and, on the settings
    page, deleting it."""
    parts = []
    if entries is not None:
        parts.append("{:,} games".format(entries))
    if generated_at is not None:
        parts.append("updated " + ago(generated_at, now))
    facets = [
        {
            "id": "index",
            "kind": "status",
            "v": 1,
            "targets": [QUICK_MENU_TARGET, SETTINGS_TARGET],
            "label": "Game index",
            "state": "ok" if index_ready else "off",
            "tone": "positive" if index_ready else "caution",
            "value": (" · ".join(parts) if parts else "Downloaded") if index_ready else "Not downloaded. Search needs it",
        },
        {
            "id": "download-index",
            "kind": "action",
            "v": 1,
            "targets": [QUICK_MENU_TARGET, SETTINGS_TARGET],
            "label": "Update the game index" if index_ready else "Download the game index",
            "sub": "Fetches the newest list of games" if index_ready else "Needed before you can search",
            "call": {"op": "downloadIndex", "kind": "job"},
        },
    ]
    if index_ready:
        facets.append({
            "id": "delete-index",
            "kind": "action",
            "v": 1,
            "targets": [SETTINGS_TARGET],
            "label": "Delete the game index",
            "sub": "Search needs it downloaded again" if size_bytes is None
            else "Frees %d MB. Search needs it downloaded again" % int(size_bytes / (1024 * 1024) + 0.5),
            "confirm": "danger",
            "call": {"op": "deleteIndex"},
        })
    return {"facets": [f for f in facets if target in f["targets"]]}


def source_form(system_id, platforms, regions):
    """`library.sources` `form`: the search field plus the platform and region filters. The platform is preselected
    only when the index has the system the form was opened from."""
    platform_options = [{"value": "", "label": "All platforms"}] + [
        {"value": p.id, "label": ("%s %s" % (p.brand, p.name)).strip()} for p in platforms]
    selected = system_id if any(p.id == system_id for p in platforms) else ""
    return view("Search games", [
        {"type": "text", "id": "query", "title": "Search", "value": ""},
        {"type": "choice", "id": "platform", "title": "Platform", "options": platform_options, "value": selected},
        {"type": "choice", "id": "region", "title": "Region",
         "options": [{"value": "", "label": "Any region"}] + [{"value": r.id, "label": r.name} for r in regions],
         "value": ""},
    ])


def search_result(entry):
    """One search result. droidtop caps an action's args at 16 KiB, so `ref` is only the slug."""
    direct = len(romgi_lib.direct_links(entry))
    return {
        "id": entry.slug,
        "title": entry.title,
        "subtitle": entry.platform,
        "columns": [", ".join(entry.regions)] if entry.regions else [],
        "badges": ["%d %s" % (direct, "download" if direct == 1 else "downloads")] if direct > 0 else [],
        "platform": entry.platform,
        "ref": {"slug": entry.slug},
    }


def detail_view(entry):
    """`library.sources` `detail`: the game, a picker over its direct downloads, and one acquire job. Torrent and
    account-only links are counted, not offered."""
    links = romgi_lib.direct_links(entry)
    skipped = len(entry.links) - len(links)
    options = [{
        "value": str(i),
        "label": " · ".join(part for part in (link.name, link.host, link.size_str) if part),
    } for i, link in enumerate(links)]
    items = [{"type": "info", "id": "platform", "title": "Platform", "value": entry.platform}]
    if entry.regions:
        items.append({"type": "info", "id": "regions", "title": "Regions", "value": ", ".join(entry.regions)})
    if options:
        items.append({"type": "choice", "id": "link", "title": "Download from", "options": options,
                      "value": options[0]["value"]})
        items.append({"type": "button", "id": "acquire", "title": "Download game", "action": {
            "kind": "job", "op": "acquire", "title": "Download %s" % entry.title, "args": {"ref": {"slug": entry.slug}},
        }})
    else:
        items.append({"type": "info", "id": "none", "title": "No direct download",
                      "subtitle": "This game is only listed with torrent or sign-in sources."})
    if options and skipped > 0:
        items.append({"type": "info", "id": "skipped", "title": "Not offered here",
                      "value": "%d torrent or sign-in %s" % (skipped, "source" if skipped == 1 else "sources")})
    return view(entry.title, items)


def _map(value):
    return value if isinstance(value, dict) else {}


# ================================================================ the plugin


class RomgiPlugin:
    """The plugin's answers to droidtop's calls and the jobs droidtop starts on it.

    `host(api, op, args, version)` is droidtop's broker call; `open_file(api, op, args, version)` the call that hands
    over a file (its reply carries `fd`); `folder` is where the index is kept (droidtop's config folder for the
    plugin, `XDG_CONFIG_HOME`), or None on a droidtop without one."""

    POLL_S = 0.5

    def __init__(self, host, open_file, folder, now=None, sleep=None):
        self.host = host
        self.open_file = open_file
        self.folder = folder
        self._now = now or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self._sleep = sleep or time.sleep
        self._cancelled = set()
        self._index_lock = threading.Lock()

    def _call(self, api, op, args):
        reply = self.host(api, op, args, 1)
        if not isinstance(reply, dict) or reply.get("ok") is not True:
            error = reply.get("error") if isinstance(reply, dict) and isinstance(reply.get("error"), dict) else {}
            raise HostError(str(error.get("code") or "FAILED"), str(error.get("message") or "%s %s failed" % (api, op)))
        data = reply.get("data")
        return data if isinstance(data, dict) else {}

    def _catalog(self):
        return romgi_lib.Catalog(self.folder) if self.folder else None

    # ------------------------------------------------------------ calls

    def handle(self, envelope):
        try:
            point, op = envelope.get("point"), envelope.get("op")
            args = _map(envelope.get("args"))
            if point == "ui.facets":
                if op == "get":
                    target = args.get("target")
                    return reply_ok(self._facets(target if isinstance(target, str) else ""))
                if op == "deleteIndex":
                    catalog = self._catalog()
                    if catalog is not None:
                        with self._index_lock:
                            catalog.delete()
                    # droidtop asks for the target's facets again after a call.
                    return reply_ok({"message": "Game index deleted"})
            if point == "library.sources":
                if op == "form":
                    return self._form(args)
                if op == "search":
                    return self._search(args)
                if op == "detail":
                    return self._detail(args)
                if op == "acquire":
                    return reply_error("UNSUPPORTED", "Acquiring runs as a job")
            return reply_error("UNSUPPORTED", "Unsupported extension point or operation")
        except Exception:
            return reply_error("FAILED", "romgi-bio could not complete the request")

    def _facets(self, target):
        catalog = self._catalog()
        ready = catalog is not None and catalog.ready()
        version = catalog.version() if ready else None
        return index_facets(
            target=target,
            index_ready=ready,
            entries=version.entries if version else None,
            generated_at=version.generated_at if version else None,
            size_bytes=version.uncompressed_size if version else None,
            now=self._now(),
        )

    @staticmethod
    def _system_id(args):
        system_id = _map(_map(args.get("context")).get("system")).get("id")
        return system_id if isinstance(system_id, str) else ""

    def _ready_catalog(self):
        catalog = self._catalog()
        return catalog if catalog is not None and catalog.ready() else None

    def _form(self, args):
        catalog = self._ready_catalog()
        if catalog is None:
            return reply_error("FAILED", INDEX_MISSING)
        return reply_ok(source_form(self._system_id(args), catalog.platforms(), catalog.regions()))

    def _search(self, args):
        catalog = self._ready_catalog()
        if catalog is None:
            return reply_error("FAILED", INDEX_MISSING)
        values = _map(args.get("values"))
        # An empty platform is the person's "All platforms"; an absent one (the default form) means the system the
        # search was opened from.
        platform = values.get("platform") if "platform" in values else self._system_id(args)
        region = values.get("region")
        query = args.get("query")
        if query is None:
            query = values.get("query")
        entries, _ = catalog.search(
            query=query if isinstance(query, str) else None,
            platforms=[platform] if isinstance(platform, str) and platform else None,
            regions=[region] if isinstance(region, str) and region else None,
            max_results=MAX_SEARCH_RESULTS,
        )
        return reply_ok({"results": [search_result(e) for e in entries]})

    def _detail(self, args):
        slug = _map(args.get("ref")).get("slug")
        if not isinstance(slug, str) or not slug:
            return reply_error("INVALID_ARGS", "Missing game reference")
        catalog = self._ready_catalog()
        if catalog is None:
            return reply_error("FAILED", INDEX_MISSING)
        entry = catalog.entry(slug)
        if entry is None:
            return reply_error("NOT_FOUND", "That game is not in the index")
        return reply_ok(detail_view(entry))

    # ------------------------------------------------------------ jobs

    def job(self, job_id, point, op, args, report):
        """A job droidtop started. The result is `{ok, error?, values?}`; values are strings."""
        try:
            if point == "ui.facets" and op == "downloadIndex":
                return self._download_index(job_id, report)
            if point == "library.sources" and op == "acquire":
                return self._acquire(args)
            return {"ok": False, "error": "Unsupported job operation"}
        except Exception:
            return {"ok": False, "error": "romgi-bio could not complete the job"}
        finally:
            self._cancelled.discard(job_id)

    def cancel(self, job_id):
        self._cancelled.add(job_id)

    def _download_index(self, job_id, report):
        catalog = self._catalog()
        if catalog is None:
            return {"ok": False, "error": NO_FOLDER}
        failed = {"ok": False, "error": "The game index could not be downloaded. Check your connection."}
        try:
            version = self._call("net", "request", {"url": romgi_lib.VERSION_URL, "method": "GET", "as": "text",
                                                    "timeoutMs": 30000})
            if version.get("status") != 200 or not isinstance(version.get("body"), str):
                return failed
            romgi_lib.IndexVersion.parse(version["body"])
            download = self._call("net", "download", {"url": romgi_lib.INDEX_GZ_URL, "name": INDEX_DOWNLOAD_NAME,
                                                      "title": "romgi-bio game index"})
            transfer = download.get("jobId")
            while True:
                if job_id in self._cancelled:
                    try:
                        self._call("job", "cancel", {"jobId": transfer})
                    except HostError:
                        pass
                    self._delete_download()
                    return {"ok": False, "error": "Cancelled"}
                status = self._call("job", "get_status", {"jobId": transfer})
                if status.get("done"):
                    if status.get("ok") is False:
                        self._delete_download()
                        return failed
                    break
                percent = status.get("percent")
                if isinstance(percent, (int, float)) and not isinstance(percent, bool):
                    report(max(0, min(100, int(percent))), "Downloading game index")
                self._sleep(self.POLL_S)
            report(100, "Unpacking game index")
            opened = self.open_file("data", "open", {"name": INDEX_DOWNLOAD_NAME, "mode": "r"}, 1)
            if not isinstance(opened, dict) or opened.get("ok") is not True or not isinstance(opened.get("fd"), int):
                self._delete_download()
                return failed
            with os.fdopen(opened["fd"], "rb") as stream, self._index_lock:
                catalog.install(stream, version["body"])
            self._delete_download()
            return {"ok": True, "values": {"message": "Game index downloaded"}}
        except (HostError, romgi_lib.CatalogError):
            self._delete_download()
            return failed

    def _delete_download(self):
        try:
            self._call("data", "delete", {"name": INDEX_DOWNLOAD_NAME})
        except HostError:
            pass

    def _acquire(self, args):
        """The chosen link as a download descriptor. The transfer is droidtop's: it queues the URL, shows it in
        Downloads and installs, and places the file in the destination folder."""
        slug = _map(args.get("ref")).get("slug")
        if not isinstance(slug, str) or not slug:
            return {"ok": False, "error": "Missing game reference"}
        catalog = self._ready_catalog()
        if catalog is None:
            return {"ok": False, "error": INDEX_MISSING}
        entry = catalog.entry(slug)
        if entry is None:
            return {"ok": False, "error": "That game is not in the index"}
        links = romgi_lib.direct_links(entry)
        choice = _map(args.get("values")).get("link")
        index = int(choice) if isinstance(choice, str) and re.fullmatch(r"\s*[+-]?[0-9]+\s*", choice, re.A) else 0
        if index < 0 or index >= len(links):
            return {"ok": False, "error": "This game has no direct download" if not links else "Pick a download source first"}
        return {"ok": True, "values": {
            "download": json.dumps(acquire_download(entry, links[index]), separators=(",", ":")),
            "message": "Queued %s" % entry.title,
        }}


# ================================================================ droidtop's entry points (plugin-api.md 1.3)

_PLUGIN = None
_PLUGIN_LOCK = threading.Lock()


def _host_open(api, op, args=None, version=1):
    import droidtop.host  # put in sys.modules by droidtop's bootstrap before plugin.py runs

    return droidtop.host.open(api, op, args or {}, version)


def _plugin():
    global _PLUGIN
    with _PLUGIN_LOCK:
        if _PLUGIN is None:
            _PLUGIN = RomgiPlugin(gg.raw_call, _host_open, os.environ.get("XDG_CONFIG_HOME") or None)
        return _PLUGIN


def handle(call_json):
    envelope = json.loads(call_json)
    if not isinstance(envelope, dict):
        return json.dumps(reply_error("INVALID_ARGS", "Invalid romgi-bio request"))
    return json.dumps(_plugin().handle(envelope))


def start_job(job_id, call, report):
    if isinstance(call, str):
        call = json.loads(call)
    if not isinstance(call, dict) or not call:
        return json.dumps({"ok": False, "error": "Missing job envelope"})
    return json.dumps(_plugin().job(job_id, call.get("point"), call.get("op"), _map(call.get("args")), report))


def cancel_job(job_id):
    _plugin().cancel(job_id)
    return "{}"
