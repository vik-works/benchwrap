import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// no @types/node in this project: just what this file reads
declare const process: { env: Record<string, string | undefined> }

// the FastAPI backend (core/app/backend) listens on 8710; another stack: VITE_PORT=5198 BACKEND_URL=http://localhost:8712
export default defineConfig({
  plugins: [react()],
  server: { port: Number(process.env.VITE_PORT ?? 5173), proxy: { '/api': process.env.BACKEND_URL ?? 'http://localhost:8710' } },
})
