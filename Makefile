# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# The push → release → deploy cycle in the right order. Make only sequences; the work is in the scripts it calls
# (core/scripts/version.py, tools/*/scripts/image*.sh, .github/workflows/release.yml, and the deployment's own deploy
# script: DEPLOY, set in a local.mk next to this file or on the command line; core/docs/deploy.md describes one).
#
#   make check                   what a release requires: versions agree, REUSE, typecheck, backend and lobby tests
#   make images                  rebuild the Capella and Papyrus puppet images (local :latest)
#   make push                    check, then push master (refuses a dirty tree or another branch)
#   make deploy                  run $(DEPLOY) for HEAD (lobby restart: instances stop, work kept); FORCE=1 passes --force
#   make deploy-all              the same with --images --reporter --caddy
#   make release                 tag vVERSION, push the tag, watch the release workflow, deploy it (when DEPLOY is set),
#                                then open the next cycle: make release NEXT=0.3.0 (default: next minor)
#   make version                 the build's version

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.PHONY: help check images push deploy deploy-all release version

VERSION := $(shell cat VERSION)
NEXT ?= $(shell python3 -c "v='$(VERSION)'.split('.'); print(f'{v[0]}.{int(v[1])+1}.0')")
# the deployment's deploy script (not part of this repository): DEPLOY := <path> in local.mk
-include local.mk
DEPLOY ?=

help:
	@sed -n '/^#   make/s/^#   //p' $(MAKEFILE_LIST)

version:
	@python3 core/scripts/version.py

check:
	python3 core/scripts/version.py check
	# one shell with -e (.ONESHELL): each step fails the target; "a && echo ok" would hide a failure
	uvx reuse lint >/dev/null || { uvx reuse lint | tail -20; exit 1; }; echo "reuse: ok"
	(cd core/app/frontend && npx --no-install tsc -b); echo "frontend typecheck: ok"
	(cd core/app/backend && .venv/bin/python -m unittest discover -s tests); echo "backend tests: ok"
	(cd core/lobby && .venv/bin/python -m unittest discover -s tests); echo "lobby tests: ok"

images:
	tools/capella/scripts/image.sh
	tools/papyrus/scripts/image-papyrus.sh

# master only, nothing uncommitted (a deploy ships HEAD; a release tags it)
define clean_master
	[ "$$(git rev-parse --abbrev-ref HEAD)" = master ] || { echo "not on master"; exit 1; }
	[ -z "$$(git status --porcelain --untracked-files=no)" ] || { echo "uncommitted changes: commit or stash first"; git status --short; exit 1; }
endef

push: check
	$(clean_master)
	git push origin master

FORCE ?=
FORCE_ARG := $(if $(FORCE),--force,)

define need_deploy
	[ -n "$(DEPLOY)" ] || { echo "DEPLOY is not set: DEPLOY := <your deploy script> in local.mk (core/docs/deploy.md)"; exit 1; }
endef

deploy:
	$(need_deploy)
	$(clean_master)
	$(DEPLOY) $(FORCE_ARG)

deploy-all: images
	$(need_deploy)
	$(clean_master)
	$(DEPLOY) --images --reporter --caddy $(FORCE_ARG)

release: push
	git fetch -q origin --tags
	[ "$$(git rev-parse HEAD)" = "$$(git rev-parse origin/master)" ] || { echo "HEAD is not origin/master"; exit 1; }
	! git rev-parse -q --verify "refs/tags/v$(VERSION)" >/dev/null || { echo "v$(VERSION) exists already: bump VERSION (core/scripts/version.py set X.Y.Z)"; exit 1; }
	@echo "== tag v$(VERSION) at $$(git rev-parse --short HEAD)"
	git tag -a "v$(VERSION)" -m "BenchWrap $(VERSION)"
	git push origin "v$(VERSION)"
	@echo "== release workflow"
	sleep 10
	run=$$(gh run list --workflow release.yml --limit 1 --json databaseId,headBranch -q '.[0] | select(.headBranch=="v$(VERSION)") | .databaseId')
	[ -n "$$run" ] || { echo "no release run for v$(VERSION) found: check gh run list"; exit 1; }
	gh run watch "$$run" --exit-status
	gh release view "v$(VERSION)" --json url -q .url
	@if [ -n "$(DEPLOY)" ]; then echo "== deploy $(VERSION)"; $(DEPLOY); else echo "== no DEPLOY set: not deployed"; fi
	@echo "== next cycle: $(NEXT)"
	python3 core/scripts/version.py set $(NEXT)
	git commit -q -s -m "Next: $(NEXT)" -- VERSION $$(git diff --name-only)
	git push origin master
	@echo "released $(VERSION); master is at $(NEXT)"
