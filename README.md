# romgi-bio for droidtop (unofficial)

An unofficial [droidtop](https://github.com/Droidtop/droidtop) plugin from the gamegrab-sources organisation: search
[romgi](https://github.com/caprado/romgi)'s game index and download the games you pick into droidtop's own library
folders. It is not part of droidtop and is not affiliated with romgi or the sites the index lists.

## How it fits droidtop

- A `python` plugin on contract 3 (droidtop `docs/plugin-api.md` 1.3, 1.10): one file, `plugin.py`. It draws
  nothing. Up to 1.3.0 it was a `flutter_embed` bundle that carried romgi's Flutter app; since 2.0.0 it needs no
  Flutter (mytop-project/tracker#634, #1025).
- `ui.facets` in the Quick Menu and on the plugin's settings page: the game index's state, **Download / Update the
  game index** (a job with progress and cancel), and **Delete the game index** on the settings page.
- `library.sources`: the search form (platform preselected from the system Get games was opened from), up to 50
  results from the local index, a detail page with a picker over the direct downloads, and a **Download game** job
  whose reply hands droidtop the file to download itself. The plugin never writes a game file.
- The index (about 58 MB to download, about 300 MB unpacked) is fetched by droidtop's `net.download`, unpacked into
  droidtop's config folder for the plugin, and read with SQLite.

## Layout

- `src/plugin.py`: droidtop's side (facets, views, jobs, entry points).
- `src/romgi_lib.py`: romgi-lib, the catalog (index files, search, games), specified in `docs/romgi-lib-api.md`.
- `build.sh` writes `build/plugin.py` with romgi-lib and the gamegrab-sources shared module (the `common`
  submodule) embedded, and `build/manifest.json`. `test_plugin.py` holds the tests.
- romgi's app and its index pipeline (`db/`) stay on `main`, the fork of romgi.

## Building and releases

Builds and tests run only in GitHub Actions (`.github/workflows/build.yml`):

- **Manual run** (Actions > Build > Run workflow) on any branch, tag or commit, `develop` included: tests and the
  unsigned bundle, nothing published.
- **Push to `unstable`, `testing` or `stable`:** the same, then the bundle is signed and published: `stable` as a
  release, `testing` and `unstable` as pre-releases (tag `plugin-unstable-<version>` for `unstable`), which the
  gamegrab-sources catalog lists in those channels. Signing needs `PLUGIN_SIGNING_KEY` and `PLUGIN_SIGNING_CERT`.

Source work goes on `develop`; a passing build's commit is then pushed to the release channels.

## Licence

GPL-3.0 (see LICENSE and NOTICE). romgi itself is MIT (LICENSE.MIT).
