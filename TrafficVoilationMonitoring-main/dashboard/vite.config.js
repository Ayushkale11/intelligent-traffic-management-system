import { defineConfig } from 'vite'

export default defineConfig({
  server: {
    port: 5174,
    proxy: { '/api': 'http://127.0.0.1:3000' }
  },
  preview: {
    port: 5174,
    proxy: { '/api': 'http://127.0.0.1:3000' }
  },
})
