// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

// set at build time (vite.config.ts define, from core/scripts/version.py)
declare const __APP_VERSION__: string

/** BenchWrap's version: X.Y.Z on a release, X.Y.Z-dev+<commit> otherwise. */
export const APP_VERSION: string = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : 'dev'
