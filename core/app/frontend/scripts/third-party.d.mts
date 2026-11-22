// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import type { Plugin } from 'vite'

/** Emits third-party-licenses.json and .txt for the packages in the production bundle (see third-party.mjs). */
export default function thirdPartyLicenses(): Plugin
