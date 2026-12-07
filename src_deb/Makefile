# 飞牛同步 Linux 版 —— 常用构建/测试入口
VERSION ?= 1.0.0
ARCH ?= arm64
PYTHON ?= python3

.PHONY: all icons deb test lint clean distclean

all: deb

icons:
	$(PYTHON) assets/make_icons.py

deb: icons
	$(PYTHON) build_deb.py --arch $(ARCH) --version $(VERSION)

test:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

# 仅做语法检查（无需第三方依赖）
lint:
	$(PYTHON) -m compileall -q src && echo "compile ok"

clean:
	rm -rf build/stage-* build/control.tar.gz build/data.tar.gz
	rm -rf src/fnos_sync/__pycache__ src/fnos_sync/gui/__pycache__ tests/__pycache__
