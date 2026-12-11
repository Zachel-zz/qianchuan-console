import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// 局域网部署：监听所有网卡，同事用 http://<本机IP>:5173 访问。
// 代理目标是「同一台机器上的后端」，所以用 127.0.0.1 即可；
// 如后端改到别的机器/端口，用环境变量 BACKEND_ORIGIN 覆盖，不要改这里。
const frontendPort = Number(process.env.FRONTEND_PORT || 5173)
const backendOrigin = process.env.BACKEND_ORIGIN || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: '0.0.0.0',
    port: frontendPort,
    strictPort: true,
    // 允许同事用「计算机名」访问（如 http://zhangsan-pc:5173），IP 访问本来就允许
    allowedHosts: true,
    proxy: {
      '/api': {
        target: backendOrigin,
        changeOrigin: true,
      },
    },
  },
})
