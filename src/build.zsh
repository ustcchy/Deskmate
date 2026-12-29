#!/bin/zsh
# Build a self-contained Apple Silicon application, without downloads or client changes.
set -euo pipefail
umask 077
builder="${0:A:h}"
src="$builder"
upgrade=0
if [[ "${1:-}" == "--upgrade" ]]; then
  # Only the installed builder runs. The new source supplies app resources and Swift inputs.
  upgrade=1
  src="${2:A}"
  shift 2
  (( $# )) || exit 1
fi
version="$(/usr/bin/plutil -extract CFBundleShortVersionString raw "$src/Info.plist")"
preview=0
if [[ "${1:-}" == "--preview" ]]; then
  preview=1
  shift
  if (( $# != 1 )); then
    print -u2 "请指定独立应用的输出路径。"
    exit 1
  fi
fi
if (( $# )); then
  out="${1:a}"
else
  out="$(/usr/bin/python3 -I "$src/releases.py" target)"
fi
if [[ -e "$out" || -L "$out" || ( $# == 0 && -e "${out:h}/.releases/$version" ) ]]; then
  print -u2 "Trio不会覆盖已有的应用。请指定另一个输出路径。"
  exit 1
fi
temp_root="${TONGZHUO_BUILD_ROOT:-${src:h}/.build/$version}"
mkdir -p "$temp_root"
base="$(/usr/bin/mktemp -d "$temp_root/native-XXXXXX")"
cache="${TONGZHUO_MODULE_CACHE:-${src:h}/.build/modules}"
app="$base/Trio.app"
res="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$res/app/web" "$base/Desk.iconset" "$cache" "${out:h}"
arch_flags=(-swift-version 5 -target arm64-apple-macosx13.0 -module-cache-path "$cache")
/usr/bin/xcrun swiftc $arch_flags -parse-as-library -O "$src/main.swift" "$src/DeepSeek.swift" -o "$app/Contents/MacOS/Tongzhuo"
if (( upgrade )); then
  /bin/cp "$builder/../Desk.icns" "$res/Desk.icns"
else
  /usr/bin/xcrun swiftc $arch_flags "$src/icon.swift" -o "$base/MakeIcon"
  "$base/MakeIcon" "$base/Desk.iconset"
  /usr/bin/iconutil -c icns "$base/Desk.iconset" -o "$res/Desk.icns"
fi
/bin/cp "$src/Info.plist" "$app/Contents/Info.plist"
if (( preview )); then
  /usr/bin/plutil -replace CFBundleIdentifier -string local.tongzhuo.Desk.Preview "$app/Contents/Info.plist"
  /usr/bin/plutil -replace CFBundleDisplayName -string "Trio" "$app/Contents/Info.plist"
fi
mkdir "$res/app/web/vendor"
resource='^((web/(vendor/)?)?[a-zA-Z0-9][a-zA-Z0-9._-]*)$'
while IFS= read -r item; do
  [[ "$item" =~ $resource && -f "$src/$item" && ! -L "$src/$item" ]] || exit 1
  /bin/cp "$src/$item" "$res/app/$item"
done < "$src/bundle.txt"
/bin/cp "$src/../tools/mac.json" "$res/agy.json"
agy="${TONGZHUO_AGY:-${src:h}/.runtime/agy}"
if [[ ! -x "$agy" ]]; then
  print -u2 '请先运行 /usr/bin/python3 -I tools/get_official.py'
  exit 1
fi
/usr/bin/codesign --verify --strict '-R=anchor apple generic and certificate leaf[subject.OU] = "EQHXZ8M8AV"' "$agy"
mkdir -p "$app/Contents/Helpers"
/bin/cp -c "$agy" "$app/Contents/Helpers/agy"
/usr/bin/plutil -lint "$app/Contents/Info.plist"
/usr/bin/codesign --force --sign - --timestamp=none "$app"
/usr/bin/codesign --verify --deep --strict "$app"
/bin/mv -n "$app" "$out"
if [[ -d "$app" ]]; then
  print -u2 "构建时目标路径发生了变化，未登记此版本。"
  exit 1
fi
if (( $# == 0 )); then
  /usr/bin/python3 -I "$src/releases.py" register
fi
print "Trio已构建　$out"

