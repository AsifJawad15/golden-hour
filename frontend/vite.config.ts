// Build and dev server. In production FastAPI serves dist/ and the API from one
// origin, so the app only ever uses relative /api paths; the proxy copies that in dev.
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: { '/api': process.env.API_URL ?? 'http://localhost:8001' },
  },
})
