#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Install Eclipse Papyrus and its add-ons from tools/papyrus/docker/<version>/sources.txt, every download checked against its
# pinned checksum. Files already in $DL (a local cache handed to the build) are used instead of downloading, if they
# match. Writes $NOTICE: what was installed, from where, under which licence, so the image says what it contains.
#
# usage: install-papyrus.sh <sources.txt>
#   DL=vendor/downloads DEST=vendor/papyrus NOTICE=vendor/papyrus-contents.txt tools/papyrus/docker/install-papyrus.sh ...  # locally
set -euo pipefail
SOURCES=$1
DL=${DL:-/tmp/downloads}
DEST=${DEST:-/opt/papyrus}
NOTICE=${NOTICE:-/opt/papyrus-contents.txt}
mkdir -p "$DL"
DL=$(cd "$DL" && pwd)

trim() { local s=$1; s=${s#"${s%%[![:space:]]*}"}; printf '%s' "${s%"${s##*[![:space:]]}"}"; }

check() { # file alg:hex -> 0 if it matches
  local f=$1 sum=$2
  local alg=${sum%%:*} want=${sum#*:}
  [ -s "$f" ] && [ "$("${alg}sum" "$f" | cut -d' ' -f1)" = "$want" ]
}

fetch_to() { # url checksum file: download to file unless a verified copy is there
  local url=$1 sum=$2 f=$3
  if check "$f" "$sum"; then
    echo "  cached  ${f#"$DL"/}" >&2
    return
  fi
  echo "  fetch   $url" >&2
  mkdir -p "$(dirname "$f")"
  curl -fsSL --retry 3 -o "$f" "$url"
  check "$f" "$sum" || {
    echo "checksum mismatch for $url: expected $sum, got $("${sum%%:*}sum" "$f" | cut -d' ' -f1)" >&2
    exit 1
  }
}

# Mirror the non-source artefacts of a p2 repository into $2, each checked against the sha-512 its (pinned)
# artifacts.xml records, so the p2 director installs from verified local files only.
mirror_p2() { # url dir "sha256:artifacts sha256:content"
  local url=$1 dir=$2 sums=$3
  local sa=${sums%% *} sc=${sums##* }
  fetch_to "$url/artifacts.xml.xz" "$sa" "$dir/artifacts.xml.xz"
  fetch_to "$url/content.xml.xz" "$sc" "$dir/content.xml.xz"
  printf 'version=1\nmetadata.repository.factory.order=content.xml.xz,\\!\nartifact.repository.factory.order=artifacts.xml.xz,\\!\n' \
    > "$dir/p2.index"
  local n=0
  while read -r cls id ver sha; do
    case "$id" in *.source) continue ;; esac
    local rel
    case "$cls" in
      osgi.bundle) rel="plugins/${id}_${ver}.jar" ;;
      org.eclipse.update.feature) rel="features/${id}_${ver}.jar" ;;
      binary) rel="binary/${id}_${ver}" ;;
      *) echo "unknown artifact classifier $cls ($id)" >&2; exit 1 ;;
    esac
    [ -n "$sha" ] || { echo "no sha-512 for $id $ver in $url/artifacts.xml.xz" >&2; exit 1; }
    fetch_to "$url/$rel" "sha512:$sha" "$dir/$rel"
    n=$((n + 1))
  done < <(xz -dc "$dir/artifacts.xml.xz" | awk '
    /<artifact / {
      match($0, /classifier=.[^\x27"]*/); c = substr($0, RSTART + 12, RLENGTH - 12)
      match($0, / id=.[^\x27"]*/); i = substr($0, RSTART + 5, RLENGTH - 5)
      match($0, /version=.[^\x27"]*/); v = substr($0, RSTART + 9, RLENGTH - 9)
      s = ""
    }
    /download.checksum.sha-512/ { match($0, /value=.[0-9a-f]*/); s = substr($0, RSTART + 7, RLENGTH - 7) }
    /<\/artifact>/ { print c, i, v, s }')
  echo "  $n artefacts verified" >&2
}

{
  echo "Third-party software in this image, as installed by tools/papyrus/docker/install-papyrus.sh."
  echo "Each item keeps its own licence files inside its installation (about.html, epl-*.html, notice.html,"
  echo "license.html in the plugins and features). Sources: where each item's authors publish it (URL below)."
  echo
} > "$NOTICE"

seen=0
while IFS='|' read -r kind name version licence holder url sum install; do
  kind=$(trim "$kind")
  [ -z "$kind" ] || [[ "$kind" == \#* ]] && continue
  name=$(trim "$name") version=$(trim "$version") licence=$(trim "$licence") holder=$(trim "$holder")
  url=$(trim "$url") sum=$(trim "$sum") install=$(trim "$install")
  case "$kind" in
    papyrus)
      echo "Papyrus $version" >&2
      f="$DL/$(basename "$url")"
      fetch_to "$url" "$sum" "$f"
      tmp=$(mktemp -d)
      # the archive records its builder's uid (1000800000), which rootless container builds cannot map
      tar --no-same-owner -xzf "$f" -C "$tmp" 2> >(grep -v LIBARCHIVE >&2)
      [ -x "$tmp/Papyrus/papyrus-desktop" ] || { echo "the archive did not unpack to Papyrus/" >&2; exit 1; }
      rm -rf "$DEST"
      mkdir -p "$(dirname "$DEST")"
      mv "$tmp/Papyrus" "$DEST"
      rmdir "$tmp"
      seen=1
      ;;
    p2repo)
      [ "$seen" = 1 ] || { echo "$name: Papyrus must come first in $SOURCES" >&2; exit 1; }
      echo "$name $version" >&2
      repo="$DL/p2-$name-$version"
      mirror_p2 "$url" "$repo" "$sum"
      "$DEST/papyrus-desktop" -nosplash -consoleLog -application org.eclipse.equinox.p2.director \
        -repository "file:$repo" -installIU "$install" \
        -destination "$DEST" -profile org.eclipse.papyrus 1>&2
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
    echo
  } >> "$NOTICE"
done < "$SOURCES"

[ "$seen" = 1 ] || { echo "no papyrus entry in $SOURCES" >&2; exit 1; }
echo "installed; contents listed in $NOTICE" >&2
