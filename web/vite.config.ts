import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../src/memory_os/static",
    emptyOutDir: true,
    assetsInlineLimit: 0, // the page's security policy allows no data: URLs
  },
});
