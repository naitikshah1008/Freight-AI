import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The browser calls /api/...; Vite forwards it to the FastAPI backend (no CORS needed).
// In Docker the backend is http://api:8000; on the host it is http://localhost:8010.
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.API_URL ?? "http://localhost:8010",
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
