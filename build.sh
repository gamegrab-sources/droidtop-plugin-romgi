#!/usr/bin/env bash
# Builds the plugin bundle (unsigned): build/manifest.json and build/plugin.py.
#
# A python-kind plugin's payload is one file, plugin.py (droidtop docs/plugin-api.md 1.3). src/plugin.py imports two
# modules with marker lines that this script replaces by the modules' text, each executed into a fresh module object
# (nothing goes into sys.modules): romgi-lib (src/romgi_lib.py) first, then the gamegrab-sources shared module
# (common/embed.py, the `common` submodule). The manifest gets the payload's hash and the published version
# <declared>-<CI run> (Droidtop/tracker#126).
#
# Never touches a key. sign.sh is the separate signing step.

set -euo pipefail
cd "$(dirname "$0")"

test -f common/gamegrab.py || { echo "common/ is empty: git submodule update --init" >&2; exit 1; }

OUT=build
rm -rf -- "${OUT:?}"
mkdir -p "$OUT"

python3 - src/plugin.py src/romgi_lib.py "$OUT/plugin.romgi.py" <<'PY'
import sys
source, library, out = sys.argv[1:]
marker = "import romgi_lib  # embedded by build.sh"
lines = open(source, encoding="utf-8").read().split("\n")
hits = [i for i, line in enumerate(lines) if line.strip() == marker]
if len(hits) != 1:
    sys.exit("src/plugin.py must contain the line %r exactly once" % marker)
lines[hits[0]] = "\n".join([
    "# romgi-lib (src/romgi_lib.py, docs/romgi-lib-api.md), embedded by build.sh.",
    "import types as _romgi_types",
    "_ROMGI_LIB_SOURCE = %r" % open(library, encoding="utf-8").read(),
    "romgi_lib = _romgi_types.ModuleType(\"romgi_lib\")",
    "exec(compile(_ROMGI_LIB_SOURCE, \"romgi_lib.py\", \"exec\"), romgi_lib.__dict__)",
    "del _ROMGI_LIB_SOURCE",
])
open(out, "w", encoding="utf-8").write("\n".join(lines))
PY
python3 common/embed.py "$OUT/plugin.romgi.py" common/gamegrab.py "$OUT/plugin.py"
rm -f -- "$OUT/plugin.romgi.py"

python3 - <<'PY'
import hashlib, json, os, sys

manifest = json.load(open("manifest.template.json"))
build = os.environ.get("DROIDTOP_PLUGIN_BUILD", "").strip()
if build:
    if not build.isdigit():
        sys.exit(f"DROIDTOP_PLUGIN_BUILD must be a CI run number, got {build!r}")
    manifest["version"] = f'{manifest["version"]}-{build}'
sha = hashlib.sha256(open("build/plugin.py", "rb").read()).hexdigest()
manifest["payload"] = [{"path": "plugin.py", "sha256": sha}]
json.dump(manifest, open("build/manifest.json", "w"), indent=2, sort_keys=True)
print(f"id={manifest['id']} version={manifest['version']} plugin.py sha256={sha}")
PY

echo "Built $OUT/manifest.json and $OUT/plugin.py (unsigned)"
