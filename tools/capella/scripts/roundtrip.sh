#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Spike 3 exit test, automated part: ELK layout -> save -> NEW JVM -> open the real Sirius editor -> save -> diff.
# usage: tools/capella/scripts/roundtrip.sh [diagram-uid]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"; cd "$ROOT"
UID_=${1:-_yYiSnHjqEea__MYrXGSERA}
PORT=8651 NAME=pm-rt SCR="${SCRATCH:-/tmp/claude-1000}/$NAME" OUT=out/roundtrip${MUTATE:+-mutated}
AIRD_Q="aird=%2FIn-Flight%20Entertainment%20System%2FIn-Flight%20Entertainment%20System.aird"
A="$AIRD_Q&uid=$UID_"
FILE="$SCR/IFE/In-Flight Entertainment System.aird"
mkdir -p "$OUT"
start() { # reuse the scratch copy as-is
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker run -d --name "$NAME" -p "$PORT:8642" -v "$SCR:/models" capella-puppet >/dev/null 2>&1
  for _ in $(seq 90); do curl -sf "localhost:$PORT/health" >/dev/null && break; sleep 2; done
  curl -s -X POST "localhost:$PORT/import?path=%2Fmodels%2FIFE" >/dev/null
  curl -s -X POST "localhost:$PORT/open?$AIRD_Q" >/dev/null
}
summary() { python3 -c "import json,sys;d=json.load(open(sys.argv[1]));print('  editor:',d.get('editor'),'| changes:',d.get('changeCount'),'| session',d.get('sessionBefore'),'->',d.get('sessionAfter'),'| editorDirty',d.get('editorDirty'),'| open',d.get('openMs'),'ms');[print('   ',k,v) for k,v in d.get('byFeature',{}).items()]" "$1"; }

echo "== 0. baseline: untouched model, real editor opened in a fresh JVM"
SCRATCH=${SCRATCH:-/tmp/claude-1000} tools/capella/scripts/fresh.sh "$NAME" "$PORT" workbench >/dev/null
cp "$FILE" "$OUT/0-original.aird"
curl -s "localhost:$PORT/openEditor?$A" > "$OUT/0-open.json"; summary "$OUT/0-open.json"

echo "== 1. fresh JVM: notation -> ELK -> layout -> save"
tools/capella/scripts/fresh.sh "$NAME" "$PORT" workbench >/dev/null
if [ "${MUTATE:-0}" = 1 ]; then echo "  mutating through real Capella tools first:"; python3 tools/capella/scripts/mutate_min.py "http://localhost:$PORT" "$UID_"; fi
curl -s "localhost:$PORT/notation?$A" > "$OUT/1-notation.json"
.venv/bin/python core/scripts/elk_layout.py "$OUT/1-notation.json" "$OUT/1-layout.json"
curl -s -X POST --data-binary @"$OUT/1-layout.json" "localhost:$PORT/layout?$A" > "$OUT/1-apply.json"
python3 -c "import json;d=json.load(open('$OUT/1-apply.json'));print('  applied: nodes',d['nodes'],'edges',d['edges'],'labels',d['labelsMoved'],'portsSnapped',d['portsSnapped'],'unknown',len(d['unknown']),d['ms'],'ms')"
curl -s -X POST "localhost:$PORT/save?$AIRD_Q" >/dev/null
cp "$FILE" "$OUT/1-elk-saved.aird"
curl -s "localhost:$PORT/svg?$A" > "$OUT/1-elk.svg"

echo "== 2. NEW JVM on the saved file: open the real editor, save, diff"
start
curl -s "localhost:$PORT/openEditor?$A" > "$OUT/2-open.json"; summary "$OUT/2-open.json"
curl -s -X POST "localhost:$PORT/save?$AIRD_Q" >/dev/null
cp "$FILE" "$OUT/2-after-editor-save.aird"
if cmp -s "$OUT/1-elk-saved.aird" "$OUT/2-after-editor-save.aird"; then
  echo "  RESULT: byte-identical after editor open + save"
else
  echo "  RESULT: differs:"; diff "$OUT/1-elk-saved.aird" "$OUT/2-after-editor-save.aird" | head -40
fi
docker rm -f "$NAME" >/dev/null 2>&1 || true
