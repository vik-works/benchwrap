// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

// The build's version for the bundle (__APP_VERSION__): core/scripts/version.py, i.e. X.Y.Z on a release tag, else
// X.Y.Z-dev+<commit>. "dev" when it cannot be determined (no python, no repository).
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

export function appVersion() {
  // a build told its version (deploy scripts, image builds without Python) needs no script
  if (process.env.BENCHWRAP_VERSION) return process.env.BENCHWRAP_VERSION
  try {
    const script = fileURLToPath(new URL('../../../scripts/version.py', import.meta.url))
    return execFileSync('python3', [script], { encoding: 'utf8' }).trim() || 'dev'
  } catch {
    return 'dev'
  }
}
