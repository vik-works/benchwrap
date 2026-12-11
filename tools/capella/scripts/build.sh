#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Build the puppet bundles (benchwrap.puppet.core + the Capella bundle) against an unpacked Capella, no Tycho/Maven.
# Output: build/benchwrap.puppet.core_<version>.jar, build/benchwrap.capella.puppet_<version>.jar (Bundle-Version)
#
# The Capella's major version picks the version-specific sources, tools/capella/puppet/src-<major> (the Compat class:
# the Capella and Sirius APIs that differ between generations), and the Java level: Capella 7 and 6 run Java 17 (6.0
# ships a JDK 17 too); Capella 5.1 runs Java 14 (--release 14, bundles declared JavaSE-11). JAVA_RELEASE and BREE override the Java level; JDK_BIN names
# a JDK's bin directory when the Capella's own JRE has no javac.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
CAPELLA="${CAPELLA_HOME:-$ROOT/vendor/capella}"
JDK="${JDK_BIN:-$CAPELLA/jre/bin}"
OUT="$ROOT/build"

GEN_JAR=$(compgen -G "$CAPELLA/plugins/org.polarsys.capella.core.data.gen_*.jar" | head -1) \
  || { echo "no Capella in $CAPELLA (no plugins/org.polarsys.capella.core.data.gen_*.jar)" >&2; exit 1; }
GEN=$(basename "$GEN_JAR" | sed -E 's/^[^_]*_([0-9]+)\..*/\1/')
COMPAT="$ROOT/tools/capella/puppet/src-$GEN"
[ -d "$COMPAT" ] || { echo "Capella $GEN is not supported (no $COMPAT)" >&2; exit 1; }
if [ "$GEN" -lt 6 ]; then
  export JAVA_RELEASE="${JAVA_RELEASE:-14}" BREE="${BREE:-JavaSE-11}"
else
  export JAVA_RELEASE="${JAVA_RELEASE:-17}" BREE="${BREE:-}"
fi
echo "Capella $GEN: src + src-$GEN, --release $JAVA_RELEASE${BREE:+, $BREE}"
rm -rf "$OUT/classes" && mkdir -p "$OUT/classes"

# Classpath: every non-source plugin jar, plus jars nested in directory-shaped bundles.
CP=$(find "$CAPELLA/plugins" -maxdepth 1 -name '*.jar' ! -name '*.source_*' | tr '\n' ':')
CP+=$(find "$CAPELLA/plugins" -mindepth 2 -maxdepth 3 -name '*.jar' | tr '\n' ':')

# javac keeps every classpath jar open (over a thousand); container builds default to a low limit
ulimit -n "$(ulimit -Hn)" 2>/dev/null || true
printf -- '-cp\n%s\n' "$CP" > "$OUT/javac.args"
bash "$ROOT/core/scripts/build-core.sh" "$JDK" "$OUT/javac.args" "$OUT"
printf -- '-cp\n%s\n' "$OUT/core-classes:$CP" > "$OUT/javac.args"
"$JDK/javac" --release "$JAVA_RELEASE" -nowarn -encoding UTF-8 @"$OUT/javac.args" -d "$OUT/classes" \
  $(find "$ROOT/tools/capella/puppet/src" "$COMPAT" -name '*.java')

cp "$ROOT/tools/capella/puppet/plugin.xml" "$OUT/classes/"
BV=$(sed -n "s/^Bundle-Version: *//p" "$ROOT/tools/capella/puppet/META-INF/MANIFEST.MF" | tr -d "\r")  # the bundle version (core/scripts/version.py keeps it = VERSION)
JAR="$OUT/benchwrap.capella.puppet_$BV.jar"
rm -f "$OUT"/benchwrap.capella.puppet_*.jar  # one version per bundle in the output (images copy benchwrap.*.jar)
MF="$ROOT/tools/capella/puppet/META-INF/MANIFEST.MF"
if [ -n "$BREE" ]; then
  # older Capella (5.1): lower execution environment; drop required bundles that do not exist there (Sirius 6.5 has
  # no separate *.model bundles)
  cp "$MF" "$OUT/capella.MF"; MF="$OUT/capella.MF"
  sed -i "s/^Bundle-RequiredExecutionEnvironment: .*/Bundle-RequiredExecutionEnvironment: $BREE/" "$MF"
  for b in $(sed -n '/^Require-Bundle:/,/^[A-Z]/p' "$MF" | tr -d '\r' | sed -E 's/^Require-Bundle://; s/^ +//; s/[ ,;].*//' | grep -v -e '^$' -e '^[A-Z]' -e '^benchwrap'); do
    compgen -G "$CAPELLA/plugins/${b}_*" >/dev/null || { echo "  (not in this Capella: $b)"; sed -i "/^ $b,\?\r\?$/d" "$MF"; }
  done
fi
"$JDK/jar" --create --file "$JAR" --manifest "$MF" -C "$OUT/classes" .
echo "built $JAR"
