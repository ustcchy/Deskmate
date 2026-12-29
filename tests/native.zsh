#!/bin/zsh -f
set -euo pipefail
umask 077
base="${0:A:h:h}"
src="$base/src"
version="$(/usr/bin/plutil -extract CFBundleShortVersionString raw "$src/Info.plist")"
out="$base/.build/$version"
mkdir -p "$out"
# The two independently launched apps must not need access to Documents.
# WebKit loads its local page from an app in the user's test cache.
state="$(mktemp -d "${TMPDIR%/}/tongzhuo-native-XXXXXX")"
testdir="$HOME/Library/Caches/local.tongzhuo.LocalTest/${state:t}"
cache="${TONGZHUO_MODULE_CACHE:-$state/modules}"
mkdir -p "$cache"
/usr/bin/xcrun swiftc -swift-version 5 -target arm64-apple-macosx13.0 -parse-as-library -module-cache-path "$cache" "$src/DeepSeek.swift" "$base/tests/DigestChecks.swift" -o "$state/check-digest"
"$state/check-digest"
mkdir -p "${testdir:h}"
mkdir "$testdir"
# Only the two directories created above belong to this run.
trap '/usr/bin/python3 -IB -c "import shutil,sys; [shutil.rmtree(p, ignore_errors=True) for p in sys.argv[1:]]" "$state" "$testdir"' EXIT
print "Native test directory: $state"
/usr/bin/python3 -IB - "$base/tests" "$testdir" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from test_codex_history import sample
sample(Path(sys.argv[2])/'.codex')
PY
installed="$testdir/Applications/同桌"
app="$installed/Trio $version.app"
# Tagged legacy clients only discover their original filename.
if [[ $# != 0 ]]; then app="$installed/同桌 $version.app"; fi
bundle="$app/Contents"
mkdir -p "$bundle/MacOS" "$bundle/Resources/app/web"
sed 's/local.tongzhuo.Desk/local.tongzhuo.LocalTest/g;s/同桌<\//同桌测试<\//g' "$src/Info.plist" > "$bundle/Info.plist"
/usr/bin/xcrun swiftc -swift-version 5 -target arm64-apple-macosx13.0 -parse-as-library -D DESK_TEST -module-cache-path "$cache" "$src/main.swift" "$src/DeepSeek.swift" -o "$bundle/MacOS/Tongzhuo"
/usr/bin/python3 -IB "$base/tools/python_runtime.py" "$bundle/Resources/python"
cp "$src"/{desk,store,desktop,bridge,turns,agents,api_agents,clients,recall,codex_history,gemini_recall,research,seminar,seminar_protocol,seminar_history,quota,releases,updater,official}.py "$bundle/Resources/app/"
cp "$src"/web/{app.js,seminar.js,seminar.css,workshop.js,workshop.css,style.css,index.html,brand.svg,markdown.js,markdown.css} "$bundle/Resources/app/web/"
mkdir "$bundle/Resources/app/web/vendor"
cp "$src"/web/vendor/{markdown-it,katex}.{min.js,LICENSE.txt} "$bundle/Resources/app/web/vendor/"
if [[ "${1:-}" == --from-2.7 ]]; then
  # Keep the exact legacy discovery and relaunch logic under a test-only ID.
  kit="$testdir/project"
  mkdir -p "$kit/dist" "$kit/src" "$kit/tools"
  cp "$src/releases.py" "$bundle/Info.plist" "$kit/src/"
  cp "$base"/tools/{legacy_update.py,LegacyUpdate.swift} "$kit/tools/"
  next="$version"
  new="$app"
  version=2.7
  app="$kit/dist/同桌 $version.app"
  cp -R "$new" "$app"
  bundle="$app/Contents"
  /usr/bin/plutil -replace CFBundleShortVersionString -string "$version" "$bundle/Info.plist"
  # Keep the legacy desktop and store API together, including old app_ref calls.
  for module in desk store desktop bridge turns agents clients recall gemini_recall quota releases; do
    git -C "$base" show "v2.7:src/$module.py" > "$bundle/Resources/app/$module.py"
  done
elif [[ "${1:-}" == --from-3.0.3 || "${1:-}" == --from-3.2 || "${1:-}" == --from-4.0 ]]; then
  # Use the tagged version’s own schema, WebKit bridge and upgrade path.
  next="$version"
  new="$app"
  version="${1#--from-}"
  app="$installed/同桌 $version.app"
  bundle="$app/Contents"
  mkdir -p "$bundle/MacOS" "$bundle/Resources/app"
  git -C "$base" archive "v$version" src | tar -xf - -C "$state"
  old="$state/src"
  sed 's/local.tongzhuo.Desk/local.tongzhuo.LocalTest/g;s/同桌<\//同桌测试<\//g' "$old/Info.plist" > "$bundle/Info.plist"
  extra=()
  if [[ -f "$old/DeepSeek.swift" ]]; then
    extra+=("$old/DeepSeek.swift")
  fi
  /usr/bin/xcrun swiftc -swift-version 5 -target arm64-apple-macosx13.0 -parse-as-library -D DESK_TEST -module-cache-path "$cache" "$old/main.swift" $extra -o "$bundle/MacOS/Tongzhuo"
  cp "$old"/*.py "$bundle/Resources/app/"
  cp -R "$old/web" "$bundle/Resources/app/"
  if [[ "$version" == 4.0 ]]; then
    /usr/bin/python3 -IB - "$old" "$state/db" <<'BASELINE'
import sys
sys.path.insert(0,sys.argv[1])
from store import Store
Store(sys.argv[2]).create('虚构整理测试',body='仅供旧版原生迁移。')
BASELINE
  fi
else
  # A public post in a relay-only test room lets WebKit exercise the native digest round-trip.
  /usr/bin/python3 -IB - "$src" "$state/db" <<'PYTEST'
import sys
sys.path.insert(0,sys.argv[1])
from store import Store
Store(sys.argv[2]).create('虚构整理测试',body='测试材料，无外部调用。')
PYTEST
  next="$(/usr/bin/python3 -I -c 'import sys; v=sys.argv[1].split("."); print(".".join(v[:2]+[str(int(v[2])+1 if len(v)>2 else 1)]))' "$version")"
  new="$installed/Trio $next.app"
  cp -R "$app" "$new"
  /usr/bin/plutil -replace CFBundleShortVersionString -string "$next" "$new/Contents/Info.plist"
fi
for item in "$app" "$new"; do
  /usr/bin/codesign --sign - "$item"
  HOME="$testdir" /usr/bin/python3 -I "$item/Contents/Resources/app/releases.py" register
done
if [[ "${1:-}" == --from-2.7 ]]; then
  HOME="$testdir" TONGZHUO_MODULE_CACHE="$cache" /usr/bin/python3 -IB "$kit/tools/legacy_update.py"
fi
result=$("$bundle/MacOS/Tongzhuo")
print "$result"
[[ "$result" == *'Native create 1'* ]]
if [[ "${1:-}" != --from-2.7 ]]; then
  [[ "$result" == *'Native settings saved'* ]]
fi
for i in {1..120}; do
  [[ -f "$state/updated" ]] && break
  sleep .15
done
if [[ ! -f "$state/updated" || "$(<"$state/updated")" != "$next" ]]; then
  [[ ! -f "$state/updated" ]] || cat "$state/updated"
  exit 1
fi
if [[ $# == 0 ]]; then
  [[ -f "$testdir/Library/Application Support/Trio/config.json" ]]
  print "PASS simulated DeepSeek key via secure sheet, status-only WebKit reply, retained after upgrade"
fi
if [[ "${1:-}" == --from-2.7 ]]; then
  [[ -d "$app" && -d "$new" && -f "$installed/.releases/$next" ]]
  print "Native migration $version -> $next, restored room in Applications, legacy copy preserved"
  exit 0
fi
/usr/bin/python3 -IB - "$state/db/discussions.sqlite3" "$version" <<'PY'
import json, pathlib, sqlite3, sys
db=sqlite3.connect(pathlib.Path(sys.argv[1]).as_uri()+'?mode=ro',uri=True)
limit,rules,pure,codex,gemini,history=db.execute(
    "SELECT peer_limit,quota_stops,pure_mode,codex_memory,gemini_memory,codex_history FROM rooms WHERE title='本机窗口验证'"
).fetchone()
expected=None if sys.argv[2]=='3.0.3' else '["b"]'
assert (limit,json.loads(rules),pure,codex,gemini,history)==(0,{'codex:10080':45},0,1,1,expected)
assert db.execute('SELECT codex_history FROM preferences WHERE id=1').fetchone()==('off',)
if sys.argv[2] not in ('3.0.3','3.2'):
    assert db.execute('SELECT body FROM study_summaries').fetchone()==('## 测试纪要\n仅使用虚构数据。',)
    assert db.execute('SELECT count(*) FROM turns').fetchone()[0]==0
    print('PASS WebKit digest selection, native test double and private storage across update')
db.close()
print('Native settings persisted after update')
PY
for i in {1..40}; do
  [[ ! -e "$app" ]] && break
  sleep .15
done
[[ ! -e "$app" && -d "$new" && ! -e "$installed/.releases/$version" ]]
print "Native update $version -> $next, restored room, old test build retired, no update loop"
