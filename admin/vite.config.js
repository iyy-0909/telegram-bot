import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// https://vite.dev/config/
export default defineConfig(({ command }) => ({
  plugins: [vue()],
  resolve: { dedupe: ['vue', 'element-plus', '@element-plus/icons-vue'] },
  esbuild: command === "build"
    ? { drop: ["console", "debugger"] }
    : undefined,
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
}))
