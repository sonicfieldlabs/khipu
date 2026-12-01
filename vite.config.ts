import { defineConfig } from "vite";
export default defineConfig({
  root: "web",
  // Absolute, so a nested page such as /stack/memory finds /assets/ (U5).
  base: "/",
  build: { outDir: "../dist", emptyOutDir: true },
  server: { strictPort: true },
  preview: { strictPort: true },
});
