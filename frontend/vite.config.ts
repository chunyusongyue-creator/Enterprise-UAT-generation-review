import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Local-only service: the dev server proxies /api to the FastAPI process so the
// browser never needs a public origin and no CORS/credential widening is added.
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8765",
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
    chunkSizeWarningLimit: 1400,
  },
});
