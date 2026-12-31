# Changelog

Pushes to `unstable`, `testing` and `stable` build, test, sign and publish the bundle when signing is configured:
`stable` as a release (`v<version>-<CI run>`), `testing` and `unstable` as pre-releases, which the gamegrab-sources
catalog lists in those channels. A manual run on any branch, tag or commit (develop included) builds and tests without
publishing. The declared version moves with changes to the plugin's sources.

## 2.0.0

- The plugin no longer needs Flutter: it is a `python` plugin (contract 3) instead of a `flutter_embed` bundle that
  carried romgi's whole app (mytop-project/tracker#634, #1025). droidtop runs it without the Flutter engine, and any
  host that runs Python plugins can run it.
- Same facets as 1.3.0 (the game index's state, download or update, and delete) and the same Get games search form,
  results, detail page and download hand-off.
- romgi's catalog is now romgi-lib (`src/romgi_lib.py`, specified in `docs/romgi-lib-api.md`), embedded in the bundle.
- romgi's own screen ("Open romgi-bio") is retired with the app: its BIOS files, PS3 licences, debrid and live
  Prowlarr and Macintosh Garden search are no longer in this plugin. BIOS files come from the BIOS plugin.
- The index is kept in droidtop's config folder for the plugin, so the index downloaded by 1.3.0 is downloaded once
  more after the update.
- Asks for less: only `raw.githubusercontent.com`, for the index.
- Releases carry the current gamegrab signing root in `droidtop-plugin-key.json` (rotated on main on 2026-11-04,
  Droidtop/tracker#876); `plugin-unstable-2.0.0-2` carried the old one.

## 1.3.0

- Contract 3, so a droidtop without facets keeps the installed version.
