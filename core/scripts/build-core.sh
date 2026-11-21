#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Build the tool-independent puppet bundle (benchwrap.puppet.core) against a tool's platform, no Tycho/Maven.
# Called by the tool build scripts, each against its own platform:
#   core/scripts/build-core.sh <jdk-bin-dir> <javac-classpath-argfile> <out-dir>
# Output: <out-dir>/benchwrap.puppet.core_0.1.0.jar, its classes in <out-dir>/core-classes (for the tool's classpath).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
JDK=$1 ARGS=$2 OUT=$3
CORE="$ROOT/puppet"
rm -rf "$OUT/core-classes" && mkdir -p "$OUT/core-classes"
ulimit -n "$(ulimit -Hn)" 2>/dev/null || true
"$JDK/javac" --release 17 -nowarn -encoding UTF-8 @"$ARGS" -d "$OUT/core-classes" \
  $(find "$CORE/src" -name '*.java')
JAR="$OUT/benchwrap.puppet.core_0.1.0.jar"
"$JDK/jar" --create --file "$JAR" --manifest "$CORE/META-INF/MANIFEST.MF" -C "$OUT/core-classes" .
echo "built $JAR"
