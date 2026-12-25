#!/bin/zsh -f
set -euo pipefail
umask 077
base="${0:A:h:h}"
src="$base/src"
version="$(/usr/bin/plutil -extract CFBundleShortVersionString raw "$src/Info.plist")"
out="$base/.build/$version"
cache="${TONGZHUO_MODULE_CACHE:-$base/.build/modules}"
mkdir -p "$out" "$cache"
# The two independently launched apps must not need access to Documents.
# WebKit loads its local page from an app in the user's test cache.
state="$(mktemp -d "${TMPDIR%/}/tongzhuo-native-XXXXXX")"
testdir="$HOME/Library/Caches/local.tongzhuo.LocalTest/${state:t}"
mkdir -p "${testdir:h}"
mkdir "$testdir"
print "Native test directory: $state"
app="$testdir/dist/同桌 $version.app"
bundle="$app/Contents"
mkdir -p "$bundle/MacOS" "$bundle/Resources/app/web"
sed 's/local.tongzhuo.Desk/local.tongzhuo.LocalTest/g;s/同桌<\//同桌测试<\//g' "$src/Info.plist" > "$bundle/Info.plist"
/usr/bin/xcrun swiftc -swift-version 5 -target arm64-apple-macosx13.0 -parse-as-library -D DESK_TEST -module-cache-path "$cache" "$src/main.swift" -o "$bundle/MacOS/Tongzhuo"
cp "$src"/{desk,store,desktop,bridge,turns,agents,clients,quota,releases}.py "$bundle/Resources/app/"
cp "$src"/web/{app.js,style.css,index.html,brand.svg} "$bundle/Resources/app/web/"
next="$(/usr/bin/python3 -I -c 'import sys; v=sys.argv[1].split("."); print(".".join(v[:2]+[str(int(v[2])+1 if len(v)>2 else 1)]))' "$version")"
new="$testdir/dist/同桌 $next.app"
cp -R "$app" "$new"
/usr/bin/plutil -replace CFBundleShortVersionString -string "$next" "$new/Contents/Info.plist"
for item in "$app" "$new"; do
  /usr/bin/codesign --sign - "$item"
  /usr/bin/python3 -I "$item/Contents/Resources/app/releases.py" register
done
result=$("$bundle/MacOS/Tongzhuo")
print "$result"
[[ "$result" == *'Native create 1'* ]]
for i in {1..120}; do
  [[ -f "$state/updated" ]] && break
  sleep .15
done
if [[ ! -f "$state/updated" || "$(<"$state/updated")" != "$next" ]]; then
  [[ ! -f "$state/updated" ]] || cat "$state/updated"
  exit 1
fi
for i in {1..40}; do
  [[ ! -e "$app" ]] && break
  sleep .15
done
[[ ! -e "$app" && -d "$new" && ! -e "$testdir/dist/.releases/$version" ]]
print "Native update $version -> $next, restored room, old test build retired, no update loop"
