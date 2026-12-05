import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command }) => {
  if (command !== 'serve') throw new Error('Gate 2 local configuration is for development only')
  return {
    plugins: [react()],
    server: {
      host: '127.0.0.1',
      port: 5174,
      strictPort: true,
      proxy: { '/api': { target: 'http://127.0.0.1:8004', changeOrigin: true } },
    },
  }
})
