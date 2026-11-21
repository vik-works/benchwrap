import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// the FastAPI backend (app/backend) listens on 8710
export default defineConfig({
  plugins: [react()],
  server: { port: Number(process.env.VITE_PORT ?? 5173), proxy: { '/api': process.env.BACKEND_URL ?? 'http://localhost:8710' } },
})
