// 配置开发代理、样式构建和浏览器环境测试。
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { proxy: Object.fromEntries(['/audits', '/invoices', '/corrections', '/health', '/samples'].map(path => [path, 'http://127.0.0.1:8000'])) },
  test: { environment: 'jsdom', setupFiles: ['./src/test-setup.ts'] },
})
