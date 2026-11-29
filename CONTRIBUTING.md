<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Contributing

Thank you for helping. A few rules keep the licensing clean and the history readable.

## Licence and sign-off

benchwrap's licence is the Apache License 2.0. Contributions are accepted under the same licence (inbound =
outbound, as in section 5 of the licence). Every commit carries a `Signed-off-by:` line (`git commit -s`), certifying
the [Developer Certificate of Origin](https://developercertificate.org/): you wrote the change or have the right to
submit it under this licence.

Do not copy code from Eclipse Capella, Sirius, Papyrus or other projects into this repository. benchwrap talks to
those tools through their APIs; their code stays under their own licences, in their own distributions.

## Files

- Every file starts with an SPDX header (copyright text and licence identifier, as in the existing files); files
  that cannot carry one are listed in `REUSE.toml`. Third-party files keep their own licence and are listed there too.
- `make check` must pass: versions, REUSE (`uvx reuse lint`), frontend typecheck, backend and lobby tests.

## Changes

- One topic per pull request, with a commit message that says what changed and why.
- Tests with the change; for the puppet and the assistant, the scripts in `tools/` describe how to exercise them.
- Security issues: not as an issue or pull request, see `SECURITY.md`.
