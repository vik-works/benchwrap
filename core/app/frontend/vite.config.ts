import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import thirdPartyLicenses from './scripts/third-party.mjs'
import { appVersion } from './scripts/version.mjs'

// no @types/node in this project: just what this file reads
declare const process: { env: Record<string, string | undefined> }

// the FastAPI backend (core/app/backend) listens on 8710; another stack: VITE_PORT=5198 BACKEND_URL=http://localhost:8712
// base './': the same build is served at any prefix (behind the lobby at <root>/ and <root>/m/<id>/; src/base.ts finds the
// API from the page's URL)
export default defineConfig({
  base: './',
  // thirdPartyLicenses: dist/third-party-licenses.{json,txt}, the notices of the packages in the bundle (Legal section)
  plugins: [react(), thirdPartyLicenses()],
  // the version shown in the footers and sent with issue reports (src/version.ts)
  define: { __APP_VERSION__: JSON.stringify(appVersion()) },
  server: { port: Number(process.env.VITE_PORT ?? 5173), proxy: { '/api': process.env.BACKEND_URL ?? 'http://localhost:8710' } },
})
