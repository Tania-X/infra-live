import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 开发时把 API 请求转给本机的 FastAPI；生产时由 FastAPI 直接托管 dist/
const API = "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/health": API,
      "/governance": API,
      "/traces": API,
      "/proposals": API,
      "/targets": API,
      "/chat": API,
      "/openapi.json": API,
      "/docs": API,
      "/redoc": API,
    },
  },
  build: { outDir: "dist" },
});
