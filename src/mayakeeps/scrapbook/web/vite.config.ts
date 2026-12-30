import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  base: "./",
  plugins: [react()],
  build: {
    rollupOptions: {
      preserveEntrySignatures: "strict",
      input: {index: "index.html", settings: "src/settings.tsx"},
      output: {
        entryFileNames: chunk => chunk.name === "settings" ? "assets/settings.js" : "assets/[name]-[hash].js",
      },
    },
  },
  server: {
    port: 5175,
    proxy: {
      "/api": "http://127.0.0.1:8420",
      "/data": "http://127.0.0.1:8420",
    },
  },
});
