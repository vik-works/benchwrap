<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Licence, third-party content and releases

benchwrap's licence is the Apache License 2.0 (`LICENSE`, `NOTICE`); every file says who holds it and under
which licence, following [REUSE](https://reuse.software) (`reuse lint`). A handful of the web frontend's build
configuration files come from the Vite project template and stay under MIT with their own copyright: `REUSE.toml`
lists them, and they never get our header. Some source files of the Papyrus puppet are adapted from DB InfraGO's EULYNX
Papyrus plugin (Apache-2.0): `WrapGuardLabelEditPart.java` (a transition label that wraps to a width stored on its
view), `TextReferences.java` (reading and writing the text references annotation), `DiagramFrameEditPart.java` (the
SysML diagram frame) and `FrameOps.java` (creating a diagram frame and guessing its kind). Each keeps their copyright
line next to ours and says what was changed, `REUSE.toml` names both holders, and `NOTICE` reproduces their notice.

Apart from these, the repository contains no third-party software and no models: Eclipse Capella (`vendor/`) and the sample model
(`models/`) are installed locally and ignored by git. The pre-commit guard (`core/scripts/check_third_party.py`) refuses
those directories, jars and archives, Capella/Sirius model files, and a new file that carries our SPDX header next to
someone else's copyright or licence notice (reused files are listed in `REUSE.toml` instead).

    prek install          # once per clone (or: pre-commit install)
    prek run -a           # all hooks over all files, e.g. before a release

A release is source only, so it redistributes nothing. `core/scripts/sbom.py <version>` writes its bill of materials to
`dist/sbom/<version>/`: an SPDX document with every file's copyright and licence (`reuse spdx`), and a CycloneDX
document with what benchwrap needs at run time (npm and PyPI packages from their registries, Eclipse bundles from
the user's Capella installation), each marked as not distributed. Built artefacts would change that: a bundled web UI
carries its libraries and needs their notices beside it, and the puppet's container image contains Capella itself,
so its publication is a redistribution of Capella: see "Releases" below.

## Releases

A tag `v<version>` runs `.github/workflows/release.yml`: REUSE and third-party checks, the puppet image built as
above and pushed to `ghcr.io/vik-works/benchwrap/puppet-capella:<version>-capella-7.0.1`, and a GitHub release with
the bills of materials: the repository's SPDX document, the CycloneDX of what benchwrap needs and what the image
installs, a scan of the whole image (OS packages included; also attached to the image as an attestation), Capella's own
`bom.json`, and `capella-contents.txt`. The image carries `LICENSE`, `NOTICE`, `LICENSES/` and `capella-contents.txt`
in `/usr/share/benchwrap/`; Capella and each add-on keep their own licence files under `/opt/capella`.

The Papyrus puppet image (`tools/papyrus/docker`) draws its labels with Google's Croscore fonts 1.31 (Arimo,
Cousine, Tinos; Copyright 2010-2014 Google Inc.) under the Apache License 2.0, the licence of benchwrap itself, downloaded
from ChromiumOS' mirror and pinned by checksum (Ubuntu's `fonts-croscore` is a later release under the SIL OFL). It
also carries, in `/usr/share/benchwrap/fonts`, Latin WOFF2 subsets of Arimo and Cousine, built by
`tools/papyrus/docker/svg-fonts.sh` with all name records kept (copyright, trademark, licence) and a README that
says what was changed (Apache-2.0 §4(b)); the licence text is in `/usr/share/benchwrap/LICENSES`. The puppet embeds
the subsets in its SVG exports under their own names. `svg-fonts.sh` refuses a font whose licence record declares a
Reserved Font Name.
