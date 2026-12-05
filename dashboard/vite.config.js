import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// During development (npm run dev) API calls go to the Python backend on port 9000.
export default defineConfig({
  plugins: [react()],
  build: { chunkSizeWarningLimit: 1500 },
  server: { port: 5173, proxy: { '/api': 'http://localhost:9000' } },
})
