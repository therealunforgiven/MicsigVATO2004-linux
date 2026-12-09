# Offline checks and the libsigrok build. No scope is required.
.PHONY: test build

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))

test:
	python3 -m unittest discover -s tests -v
	gcc -std=c11 -Wall -Wextra -Werror -o /tmp/vto-test-frame \
		tests/test_frame.c -Isrc/hardware/micsig-vto2004
	/tmp/vto-test-frame

build:
	bash scripts/build-libsigrok.sh
