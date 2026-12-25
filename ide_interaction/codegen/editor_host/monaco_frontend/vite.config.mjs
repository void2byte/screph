import { defineConfig } from "vite";

export default defineConfig({
  base: "./",
  build: {
    outDir: "../monaco_assets",
    emptyOutDir: false,
    sourcemap: false,
    target: "es2022",
    rollupOptions: {
      input: "index.html",
    },
  },
  server: {
    host: "127.0.0.1",
    strictPort: false,
  },
});
