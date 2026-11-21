#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Build the puppet bundle against an unpacked Capella, no Tycho/Maven.
# Output: build/modelspaces.capella.puppet_0.1.0.jar
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CAPELLA="${CAPELLA_HOME:-$ROOT/vendor/capella}"
JDK="$CAPELLA/jre/bin"
OUT="$ROOT/build"
rm -rf "$OUT/classes" && mkdir -p "$OUT/classes"

# Classpath: every non-source plugin jar, plus jars nested in directory-shaped bundles.
CP=$(find "$CAPELLA/plugins" -maxdepth 1 -name '*.jar' ! -name '*.source_*' | tr '\n' ':')
CP+=$(find "$CAPELLA/plugins" -mindepth 2 -maxdepth 3 -name '*.jar' | tr '\n' ':')

# javac keeps every classpath jar open (over a thousand); container builds default to a low limit
ulimit -n "$(ulimit -Hn)" 2>/dev/null || true
"$JDK/javac" --release 17 -nowarn -encoding UTF-8 -cp "$CP" -d "$OUT/classes" \
  $(find "$ROOT/puppet/src" -name '*.java')

cp "$ROOT/puppet/plugin.xml" "$OUT/classes/"
JAR="$OUT/modelspaces.capella.puppet_0.1.0.jar"
"$JDK/jar" --create --file "$JAR" --manifest "$ROOT/puppet/META-INF/MANIFEST.MF" -C "$OUT/classes" .
echo "built $JAR"
