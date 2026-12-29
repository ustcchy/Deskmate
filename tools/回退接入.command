#!/bin/zsh -f
set -eu
base="$HOME/Library/Application Support/Tongzhuo"
installer="$base/同桌.app/Contents/Resources/app/setup_local.py"
if [[ ! -f "$installer" ]]; then
   installer="$(/usr/bin/dirname "$0")/../src/setup_local.py"
fi
if [[ ! -f "$base/installed.json" && ! -f "$base/pending.json" ]]; then
   print "当前没有活动的 Trio 接入。"
   exit 0
fi
print "回退仅移除 Trio 的两条 MCP 接入，保留本机讨论、应用和备份。不重启客户端。"
/usr/bin/python3 -I "$installer" preview-remove
print ""
printf "确认回退？输入 y 并回车，直接回车则取消。 "
IFS= read -r choice
if [[ "$choice" == 'y' || "$choice" == 'Y' ]]; then
    /usr/bin/python3 -I "$installer" remove
    print "若客户端还列出工具，等方便时刷新 MCP 列表或重开窗口。"
else
    print "已取消。"
fi
