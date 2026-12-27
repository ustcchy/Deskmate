SHELL := /bin/zsh
PYTHON := /usr/bin/python3

.PHONY: help prepare build verify test test-python test-web test-native open
help:
	@echo "make prepare     首次下载并校验 Antigravity CLI"
	@echo "make build       构建并登记新版本到 ~/Applications/同桌"
	@echo "make verify      核对当前版本、签名和构建记录"
	@echo "make test        运行 Python、网页和原生切换测试"
	@echo "make open        打开已登记的本机最新版"

prepare:
	@test -x .runtime/agy || $(PYTHON) -I tools/get_official.py

build:
	/bin/zsh src/build.zsh

verify:
	$(PYTHON) -I src/releases.py verify

test: test-python test-web test-native

test-python: verify
	$(PYTHON) -B -m unittest discover -s tests -v

test-web:
	node tests/layout.cjs markdown
	node tests/layout.cjs
	node tests/layout.cjs focus
	node tests/layout.cjs research

test-native:
	/bin/zsh tests/native.zsh

open:
	./打开同桌.command
