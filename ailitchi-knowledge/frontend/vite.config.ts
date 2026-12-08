/**
 * 文件名称：Vite 配置
 *
 * 职责：启用 React 插件，并在本地开发时把 /api 请求代理到 Ailitchi Backend。
 * 使用方式：可通过 VITE_DEV_PROXY_TARGET 覆盖后端地址，默认指向当前内网测试服务器 192.168.126.120:8001。
 */

import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        "/api": {
          target: env.VITE_DEV_PROXY_TARGET || "http://192.168.126.120:8001",
          changeOrigin: true,
        },
      },
    },
  };
});
