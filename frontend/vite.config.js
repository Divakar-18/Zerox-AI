import { defineConfig } from "vite";

export default defineConfig({
  server: {
    proxy: Object.fromEntries(
      ["/v1", "/health", "/docs", "/openapi.json"].map(path => [
        path, process.env.ZEROX_API_URL || "http://127.0.0.1:8000",
      ]),
    ),
  },
});
