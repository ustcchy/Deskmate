SHELL := /bin/zsh
PYTHON := /usr/bin/python3

.PHONY: windows test-windows-web help prepare build preview share github-release verify test test-isolated test-python test-web test-native open
help:
	@echo "make windows     生成 Windows x64 免安装包与 SHA-256，需要 .NET 8 运行时"
	@echo "make test-windows-web  使用 WebView2 消息协议验证研讨界面"
	@echo "make prepare     首次下载并校验内置 Python 运行时"
	@echo "make build       构建并登记新版本到本机应用目录"
	@echo "make preview     在当前项目中构建独立应用"
	@echo "make share       编译、签名并生成 Mac 安装 DMG、更新 ZIP 和校验清单"
	@echo "make github-release  为已推送的正式标签发布 GitHub 下载包"
	@echo "make verify      核对当前版本、签名和构建记录"
	@echo "make test        运行 Python、网页和原生切换测试"
	@echo "make test-isolated  用临时签名包运行 Python 测试，无需安装"
	@echo "make open        打开已登记的本机最新版"

windows:
	$(PYTHON) -IB tools/windows.py

test-windows-web:
	node tests/layout.cjs trio windows

prepare:
	$(PYTHON) -IB tools/python_runtime.py

build:
	/bin/zsh src/build.zsh

preview:
	/bin/zsh src/build.zsh --preview "Trio $$(/usr/bin/plutil -extract DeskProductVersion raw src/Info.plist).app"

share:
	$(PYTHON) -IB tools/share.py

github-release:
	$(PYTHON) -IB tools/github_release.py

verify:
	$(PYTHON) -I src/releases.py verify

test: test-python test-web test-native

test-isolated:
	$(PYTHON) -IB tests/isolated.py

test-python: verify
	$(PYTHON) -B -m unittest discover -s tests -v

test-web:
	node tests/layout.cjs markdown
	node tests/layout.cjs
	node tests/layout.cjs focus
	node tests/layout.cjs research
	node tests/layout.cjs seminar
	node tests/layout.cjs trio

test-native:
	/bin/zsh tests/native.zsh

open:
	"./打开 Trio.command"
