import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { gzipSync } from 'node:zlib'
import { noEval } from './scripts/no-eval.mjs'

// Puts a compressed copy beside each file that gets much smaller. The server sends that one.
const pack = {
  name: 'pack',
  apply: 'build',
  closeBundle() {
    for (const f of readdirSync('dist', { recursive: true, withFileTypes: true })) {
      if (!f.isFile() || !/\.(js|css|wasm|stl|xml)$/.test(f.name)) continue
      const path = `${f.parentPath || f.path}/${f.name}`
      const raw = readFileSync(path)
      const small = gzipSync(raw, { level: 9 })
      if (raw.length > 2000 && small.length < raw.length * 0.9) writeFileSync(`${path}.gz`, small)
    }
  },
}

// Vite config: proxy /api to backend running on localhost:8001
export default defineConfig({
  plugins: [noEval, react(), pack],
  optimizeDeps: { exclude: ['@mujoco/mujoco'] },
  test: { testTimeout: 60_000, server: { deps: { inline: ['@mujoco/mujoco'] } } }, // tests run the same engine as visitors
  build: { chunkSizeWarningLimit: 700 },
  server: {
    host: '0.0.0.0',
    port: 5000,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8001',
        changeOrigin: true,
        secure: false
      }
    }
  },
  preview: {
    host: '0.0.0.0',
    port: 5000,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8001',
        changeOrigin: true,
        secure: false
      }
    }
  }
})
