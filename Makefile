# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# The push → release → deploy cycle in the right order. Make only sequences; the work is in the scripts it calls
# (core/scripts/version.py, tools/*/scripts/image*.sh, core/lobby/deploy/eddie/deploy.sh, .github/workflows/release.yml).
#
#   make check                   what a release requires: versions agree, REUSE, typecheck, backend and lobby tests
#   make images                  rebuild the Capella and Papyrus puppet images (local :latest)
#   make push                    check, then push master (refuses a dirty tree or another branch)
#   make deploy                  deploy HEAD to eddie (lobby restart: instances stop, work kept); lists who is connected and refuses then, unless FORCE=1
#   make deploy-all              the same with images, reporter relay and Caddy parts
#   make release                 tag vVERSION, push the tag, watch the release workflow, deploy it to eddie,
#                                then open the next cycle: make release NEXT=0.3.0 (default: next minor)
#   make version                 the build's version

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.PHONY: help check images push deploy deploy-all release version

VERSION := $(shell cat VERSION)
NEXT ?= $(shell python3 -c "v='$(VERSION)'.split('.'); print(f'{v[0]}.{int(v[1])+1}.0')")
DEPLOY := core/lobby/deploy/eddie/deploy.sh

help:
	@sed -n '/^#   make/s/^#   //p' $(MAKEFILE_LIST)

version:
	@python3 core/scripts/version.py

check:
	python3 core/scripts/version.py check
	uvx reuse lint >/dev/null && echo "reuse: ok"
	(cd core/app/frontend && npx --no-install tsc -b) && echo "frontend typecheck: ok"
	(cd core/app/backend && .venv/bin/python -m unittest discover -s tests) && echo "backend tests: ok"
	(cd core/lobby && .venv/bin/python -m unittest discover -s tests) && echo "lobby tests: ok"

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

deploy:
	$(clean_master)
	$(DEPLOY) $(FORCE_ARG)

deploy-all: images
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
	@echo "== deploy $(VERSION) to eddie"
	$(DEPLOY)
	@echo "== next cycle: $(NEXT)"
	python3 core/scripts/version.py set $(NEXT)
	git commit -q -m "Next: $(NEXT)" -- VERSION $$(git diff --name-only)
	git push origin master
	@echo "released $(VERSION); master is at $(NEXT)"
