#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Install Capella and its add-ons from tools/capella/docker/<version>/sources.txt, every download checked against its pinned
# checksum. Files already in $DL (a local cache handed to the build) are used instead of downloading, if they match.
# Writes $NOTICE: what was installed, from where, under which licence, so the image says what it contains.
#
# usage: install-capella.sh <sources.txt> <dropins: all | none | Name,Name,...>
set -euo pipefail
SOURCES=$1
WANT=${2:-all}
DL=${DL:-/tmp/downloads}
DEST=${DEST:-/opt/capella}
NOTICE=${NOTICE:-/opt/capella-contents.txt}
mkdir -p "$DL"

trim() { local s=$1; s=${s#"${s%%[![:space:]]*}"}; printf '%s' "${s%"${s##*[![:space:]]}"}"; }

fetch() { # url checksum -> path of a verified file
  local url=$1 sum=$2 f
  f="$DL/$(basename "$url")"
  local alg=${sum%%:*} want=${sum#*:}
  if [ -s "$f" ] && [ "$("${alg}sum" "$f" | cut -d' ' -f1)" = "$want" ]; then
    echo "  cached  $(basename "$f")" >&2
  else
    echo "  fetch   $url" >&2
    curl -fsSL --retry 3 -o "$f" "$url"
    local got
    got=$("${alg}sum" "$f" | cut -d' ' -f1)
    if [ "$got" != "$want" ]; then
      echo "checksum mismatch for $url: expected $alg $want, got $got" >&2
      exit 1
    fi
  fi
  printf '%s' "$f"
}

selected() { # name -> 0 if this add-on is wanted
  case "$WANT" in
    all) return 0 ;;
    none | "") return 1 ;;
    *) [[ ",$WANT," == *",$1,"* ]] ;;
  esac
}

{
  echo "Third-party software in this image, as installed by tools/capella/docker/install-capella.sh."
  echo "Each item keeps its own licence files inside its installation (about.html, epl-*.html, notice.html,"
  echo "license.html in the plugins and features). Sources: where each item's authors publish it (URL below)."
  echo
} > "$NOTICE"

seen_capella=0
while IFS='|' read -r kind name version licence holder url sum install; do
  kind=$(trim "$kind")
  [ -z "$kind" ] || [[ "$kind" == \#* ]] && continue
  name=$(trim "$name") version=$(trim "$version") licence=$(trim "$licence") holder=$(trim "$holder")
  url=$(trim "$url") sum=$(trim "$sum") install=$(trim "$install")
  case "$kind" in
    capella)
      echo "Capella $version" >&2
      f=$(fetch "$url" "$sum")
      mkdir -p "$(dirname "$DEST")"
      tar -xzf "$f" -C "$(dirname "$DEST")"
      [ -x "$DEST/capella" ] || { echo "the archive did not unpack to $DEST" >&2; exit 1; }
      # Capella's sample models (EPL-2.0, part of the archive): the zip kept in one place, the rest dropped
      # (7.x and 6.0 unpack them next to capella/, 5.1 inside it)
      mkdir -p "${SAMPLES:-/opt/capella-samples}"
      for d in "$(dirname "$DEST")/samples" "$DEST/samples"; do
        [ -d "$d" ] || continue
        find "$d" -maxdepth 1 -name '*.zip' -exec cp {} "${SAMPLES:-/opt/capella-samples}/" \;
        rm -rf "$d"
      done
      seen_capella=1
      ;;
    updatesite)
      selected "$name" || { echo "skip    $name" >&2; continue; }
      [ "$seen_capella" = 1 ] || { echo "$name: Capella must come first in $SOURCES" >&2; exit 1; }
      echo "$name $version" >&2
      f=$(fetch "$url" "$sum")
      "$DEST/capella" -nosplash -consoleLog -application org.eclipse.equinox.p2.director \
        -repository "jar:file:$f!/" -installIU "$install" \
        -destination "$DEST" -profile DefaultProfile 1>&2
      ;;
    dropin)
      selected "$name" || { echo "skip    $name" >&2; continue; }
      echo "$name $version" >&2
      f=$(fetch "$url" "$sum")
      mkdir -p "$DEST/dropins"
      cp "$f" "$DEST/dropins/$install"
      ;;
    *)
      echo "unknown kind '$kind' in $SOURCES" >&2
      exit 1
      ;;
  esac
  {
    echo "$name $version"
    echo "  licence:  $licence"
    echo "  holder:   $holder"
    echo "  source:   $url"
    echo "  checksum: $sum"
    if [ "$kind" = dropin ] && [ "$licence" = Apache-2.0 ]; then
      echo "  The jar carries no licence text of its own. Copyright $holder;"
      echo "  licence: Apache License, Version 2.0 (/usr/share/benchwrap/LICENSES/Apache-2.0.txt)."
    fi
    echo
  } >> "$NOTICE"
done < "$SOURCES"

[ "$seen_capella" = 1 ] || { echo "no capella entry in $SOURCES" >&2; exit 1; }
echo "installed; contents listed in $NOTICE" >&2
