/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  // `npm run build` writes the app into the Python package, and `rca serve` serves it.
  build: { outDir: '../src/rca/web/static', emptyOutDir: true },
  // `npm run dev` serves the app with live reload and forwards API calls to `rca serve` on port 8000.
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
  test: { environment: 'jsdom', setupFiles: './src/test/setup.ts' },
})
