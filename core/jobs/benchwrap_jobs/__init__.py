# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Jobs on untrusted input, shared by the lobby and the backend (both put core/jobs on sys.path): archive (project
archives: checks, detection, unpacking), intake (quarantine, type sniffing, sha256, a child's environment), runner (the
seam: JobSpec, Runner, SubprocessRunner, validate_output), worker (the sandbox's side). core/docs/security-uploads.md
has the threat model."""
