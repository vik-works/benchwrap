#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# The fonts the puppet embeds in its SVG export (RenderOps.withEmbeddedFonts): Latin subsets, as WOFF2, of the fonts the
# state machine labels are measured with, so that a browser without them draws the text with the same advances.
# Kerning tables are dropped: the labels are measured without kerning (AWT), and a browser would otherwise kern.
#   svg-fonts.sh <out dir>      (needs fonttools with brotli and Croscore 1.31 in /usr/share/fonts/truetype/croscore)
set -euo pipefail
out=${1:?out dir}
mkdir -p "$out"
# Basic Latin, Latin-1, Latin Extended-A, general punctuation, euro, arrows, a few math signs
ranges="U+0020-007E,U+00A0-017F,U+2010-2027,U+2030-203A,U+20AC,U+2190-2195,U+2212,U+2260,U+2264-2265"
index="$out/fonts.txt"
: > "$index"
# Only fonts that reserve no name: a subset is a modified font, and a Reserved Font Name (SIL OFL) would have to go.
# The licence record (name ID 13) says so if a font has one; refuse those.
no_reserved_name() {
  python3 - "$1" <<'PY'
import sys
from fontTools.ttLib import TTFont
lic = TTFont(sys.argv[1])["name"].getDebugName(13) or ""
if "reserved font name" in lic.lower():
    sys.exit(f"{sys.argv[1]}: declares a Reserved Font Name: {lic[:200]}")
PY
}
# fonts.txt: family the SVG names|family of the embedded subset|weight|style|file. The subsets keep their names (and
# all name records: --name-IDs, fontTools 4.29 keeps only 0-6 by default), so their copyright, trademark and licence
# records travel with them. "Liberation Sans/Mono", which older models name, get the same subsets (FontAliases maps
# the figures' fonts; this covers any text that still names them).
add() { # embedded-family weight style file [also-named...]
  local fam=$1 weight=$2 style=$3 file=$4 name
  shift 4
  name="$(basename "$file" .ttf).woff2"
  no_reserved_name "$file"
  python3 -m fontTools.subset "$file" --unicodes="$ranges" --flavor=woff2 --output-file="$out/$name" \
    --layout-features='' --drop-tables+=kern,GPOS,GSUB --no-hinting --desubroutinize --name-IDs='*'
  no_reserved_name "$out/$name"
  for named in "$fam" "$@"; do
    printf '%s|%s|%s|%s|%s\n' "$named" "$fam" "$weight" "$style" "$name" >> "$index"
  done
}
cros=/usr/share/fonts/truetype/croscore
for f in "Arimo:Liberation Sans" "Cousine:Liberation Mono"; do
  fam=${f%%:*} alias=${f#*:}
  add "$fam" normal normal "$cros/$fam-Regular.ttf" "$alias"
  add "$fam" bold normal "$cros/$fam-Bold.ttf" "$alias"
  add "$fam" normal italic "$cros/$fam-Italic.ttf" "$alias"
  add "$fam" bold italic "$cros/$fam-BoldItalic.ttf" "$alias"
done
cat > "$out/README" <<'EOT'
Fonts embedded (as @font-face data URIs) in the SVG images the benchwrap Papyrus puppet exports, so that state
machine labels render with the metrics they were laid out with. Each file is a subset (Latin characters, no hinting,
no kerning or other layout tables; all name records kept) of a font in /usr/share/fonts/truetype/croscore,
converted to WOFF2 with fonttools by benchwrap's svg-fonts.sh:

  Arimo, Cousine    Croscore fonts 1.31 (croscorefonts-1.31.0 from ChromiumOS' mirror),
                    Copyright 2010-2014 Google Inc.; Arimo and Cousine are trademarks of Google Inc.
                    Licensed under the Apache License, Version 2.0:
                    /usr/share/benchwrap/LICENSES/Apache-2.0.txt (http://www.apache.org/licenses/LICENSE-2.0).

The subsets are modified versions of these fonts (characters, hinting and layout tables removed, converted to
WOFF2); their outlines and names are unchanged. The complete fonts are in /usr/share/fonts/truetype/croscore.
EOT
ls -l "$out" >&2
