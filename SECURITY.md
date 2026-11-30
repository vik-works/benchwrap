<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately, not in a public issue:

- through GitHub's private vulnerability reporting (this repository's **Security** tab, "Report a vulnerability"), or
- through the contact in the maintainer's imprint, <https://vik.works/impressum>.

Describe what is affected (version or commit, component, deployment profile), how to reproduce it, and what an
attacker gains. We acknowledge a report within 5 working days, keep you informed while we work on it, and credit you
in the release notes unless you prefer not to be named. Please give us a reasonable time to fix it before you
disclose it.

## Supported versions

benchwrap is a proof of concept (0.x), not production-grade software: it has no authentication of its own (see the
README's status note). Security fixes go into the latest release; there are no maintenance branches yet.

## Scope

In scope: this repository's code (backend, lobby, puppets, frontend, reporter) and the puppet images built from it.
Of particular interest: one visitor reaching another project's or another session's data, escaping the puppet
container or the service account's limits, and the assistant acting beyond what the user approved.
Out of scope: vulnerabilities of Eclipse Capella, Eclipse Papyrus and their add-ons themselves (please report those
to their projects), and deployments of third parties.
