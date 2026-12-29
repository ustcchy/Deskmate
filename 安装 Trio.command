#!/bin/zsh -f
set -eu
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
cd "${0:A:h}"
print 'Trio · 首次安装'
print '请先保存草稿并退出旧版应用。讨论、设置和登录目录将保留。'
if [[ "$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null || true)" != 1 ]] || (( ${$(sw_vers -productVersion)%%.*} < 13 )); then
  print -u2 '需要搭载 Apple 芯片并运行 macOS 13 或更高版本的 Mac。'
  exit 1
fi
if ! xcode-select -p >/dev/null 2>&1 || ! xcrun --find swiftc >/dev/null 2>&1; then
  print '首次编译需要 Apple 命令行工具。请在系统提示中选择安装，完成后再双击本文件。'
  xcode-select --install || true
  exit 0
fi
exec /usr/bin/python3 -IB tools/install.py
