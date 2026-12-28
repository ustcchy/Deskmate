#!/bin/zsh
# Build a self-contained Apple Silicon application, without downloads or client changes.
set -euo pipefail
umask 077
src="${0:A:h}"
version="$(/usr/bin/plutil -extract CFBundleShortVersionString raw "$src/Info.plist")"
preview=0
if [[ "${1:-}" == "--preview" ]]; then
  preview=1
  shift
  if (( $# != 1 )); then
    print -u2 "请指定独立试用包的输出路径。"
    exit 1
  fi
fi
if (( $# )); then
  out="${1:a}"
else
  out="$(/usr/bin/python3 -I "$src/releases.py" target)"
fi
if [[ -e "$out" || -L "$out" || ( $# == 0 && -e "${out:h}/.releases/$version" ) ]]; then
  print -u2 "同桌不会覆盖已有的应用。请指定另一个输出路径。"
  exit 1
fi
temp_root="${TONGZHUO_BUILD_ROOT:-${src:h}/.build/$version}"
mkdir -p "$temp_root"
base="$(/usr/bin/mktemp -d "$temp_root/native-XXXXXX")"
cache="${TONGZHUO_MODULE_CACHE:-${src:h}/.build/modules}"
app="$base/同桌.app"
res="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$res/app/web" "$base/Desk.iconset" "$cache" "${out:h}"
arch_flags=(-swift-version 5 -target arm64-apple-macosx13.0 -module-cache-path "$cache")
/usr/bin/xcrun swiftc $arch_flags -parse-as-library -O "$src/main.swift" "$src/DeepSeek.swift" -o "$app/Contents/MacOS/Tongzhuo"
/usr/bin/xcrun swiftc $arch_flags "$src/icon.swift" -o "$base/MakeIcon"
"$base/MakeIcon" "$base/Desk.iconset"
/usr/bin/iconutil -c icns "$base/Desk.iconset" -o "$res/Desk.icns"
/bin/cp "$src/Info.plist" "$app/Contents/Info.plist"
if (( preview )); then
  /usr/bin/plutil -replace CFBundleIdentifier -string local.tongzhuo.Desk.Preview "$app/Contents/Info.plist"
  /usr/bin/plutil -replace CFBundleDisplayName -string "同桌试用" "$app/Contents/Info.plist"
fi
/bin/cp "$src"/{desk,bridge,store,desktop,agents,clients,recall,codex_history,gemini_recall,research,seminar,seminar_protocol,seminar_history,quota,turns,setup_local,releases}.py "$res/app/"
/bin/cp "$src"/web/{app.js,seminar.js,seminar.css,workshop.js,workshop.css,style.css,index.html,brand.svg,markdown.js,markdown.css} "$res/app/web/"
mkdir "$res/app/web/vendor"
/bin/cp "$src"/web/vendor/{markdown-it,katex}.{min.js,LICENSE.txt} "$res/app/web/vendor/"
agy="${src:h}/.runtime/agy"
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
print "同桌已构建　$out"

