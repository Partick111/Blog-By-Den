import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  },
  server: {
    port: 2026,
    host: true,
    open: false,
    // 开发期将 /api 请求代理到 Django 后端（blog_terminal/，默认 127.0.0.1:8080）
    // /ws 为 AI 助手流式问答的 WebSocket（Django Channels/daphne，ASGI 服务）
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8080',
        changeOrigin: true
      },
      // 后端媒体文件：音乐上传后的播放地址 /media/music/<file>
      // （开发期 Django DEBUG=True 直接 serve，生产由 Nginx alias 提供）
      '/media': {
        target: 'http://127.0.0.1:8080',
        changeOrigin: true
      },
      '/ws': {
        target: 'ws://127.0.0.1:8080',
        ws: true,
        changeOrigin: true
      }
    }
  }
})
