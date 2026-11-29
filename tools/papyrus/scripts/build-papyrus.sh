#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Build the Papyrus puppet bundles (benchwrap.puppet.core + the Papyrus bundle) against an unpacked Papyrus (with
# SysML 1.6 installed), no Tycho/Maven.
# Its JustJ JRE is a full JDK (javac included).
# Output: build/papyrus/benchwrap.puppet.core_<version>.jar, build/papyrus/benchwrap.papyrus.puppet_<version>.jar (Bundle-Version)
#   PAPYRUS_HOME=vendor/papyrus tools/papyrus/scripts/build-papyrus.sh     # locally (tools/papyrus/docker/install-papyrus.sh with DEST=vendor/papyrus)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PAPYRUS="${PAPYRUS_HOME:-$ROOT/vendor/papyrus}"
JDK=$(ls -d "$PAPYRUS"/plugins/org.eclipse.justj.openjdk.hotspot.jre.full.linux.x86_64_*/jre/bin | head -1)
OUT="$ROOT/build/papyrus"
rm -rf "$OUT/classes" && mkdir -p "$OUT/classes"

# Classpath: every non-source plugin jar, plus jars nested in directory-shaped bundles.
CP=$(find "$PAPYRUS/plugins" -maxdepth 1 -name '*.jar' ! -name '*.source_*' | tr '\n' ':')
CP+=$(find "$PAPYRUS/plugins" -mindepth 2 -maxdepth 3 -name '*.jar' ! -path '*/jre/*' | tr '\n' ':')

# javac keeps every classpath jar open (close to two thousand); container builds default to a low limit
ulimit -n "$(ulimit -Hn)" 2>/dev/null || true
# the classpath is longer than the kernel's argument limit: hand it over in an argument file
printf -- '-cp\n%s\n' "$CP" > "$OUT/javac.args"
bash "$ROOT/core/scripts/build-core.sh" "$JDK" "$OUT/javac.args" "$OUT"
printf -- '-cp\n%s\n' "$OUT/core-classes:$CP" > "$OUT/javac.args"
"$JDK/javac" --release 17 -nowarn -encoding UTF-8 @"$OUT/javac.args" -d "$OUT/classes" \
  $(find "$ROOT/tools/papyrus/puppet/src" -name '*.java')

cp "$ROOT/tools/papyrus/puppet/plugin.xml" "$OUT/classes/"
BV=$(sed -n "s/^Bundle-Version: *//p" "$ROOT/tools/papyrus/puppet/META-INF/MANIFEST.MF" | tr -d "\r")  # the bundle version (core/scripts/version.py keeps it = VERSION)
JAR="$OUT/benchwrap.papyrus.puppet_$BV.jar"
rm -f "$OUT"/benchwrap.papyrus.puppet_*.jar  # one version per bundle in the output (images copy benchwrap.*.jar)
"$JDK/jar" --create --file "$JAR" --manifest "$ROOT/tools/papyrus/puppet/META-INF/MANIFEST.MF" -C "$OUT/classes" .
echo "built $JAR"
