import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

export default defineConfig(({ mode }) => {
  // 开发代理目标：默认本机 8080，可用 blog/.env 的 VITE_DEV_PROXY_TARGET 覆盖
  // （仅影响 dev server；生产由 Nginx 反代 /api、/media、/ws）
  const proxyTarget = loadEnv(mode, process.cwd()).VITE_DEV_PROXY_TARGET || 'http://127.0.0.1:8080'
  const wsTarget = proxyTarget.replace(/^http/, 'ws')

  return {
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
      // 开发期将 /api、/media 请求代理到 Django 后端（blog_terminal/）
      // /ws 为 AI 助手流式问答的 WebSocket（Django Channels/daphne，ASGI 服务）
      proxy: {
        '/api': {
          target: proxyTarget,
          changeOrigin: true
        },
        // 后端媒体文件：音乐上传后的播放地址 /media/music/<file>
        // （开发期 Django DEBUG=True 直接 serve，生产由 Nginx alias 提供）
        '/media': {
          target: proxyTarget,
          changeOrigin: true
        },
        // SEO 端点（后端动态生成；生产由 Nginx 反代到 Django）
        '/sitemap.xml': {
          target: proxyTarget,
          changeOrigin: true
        },
        '/robots.txt': {
          target: proxyTarget,
          changeOrigin: true
        },
        '/ws': {
          target: wsTarget,
          ws: true,
          changeOrigin: true
        }
      }
    }
  }
})
