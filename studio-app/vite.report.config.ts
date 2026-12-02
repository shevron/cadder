// The design diff report: report.html with everything inlined (vite-plugin-singlefile), written
// beside the studio's page as report.html; cadder.diff.report fills in the data. Runs after the
// studio's build (`npm run build`), which empties the folder.
import { defineConfig } from "vite";
import { viteSingleFile } from "vite-plugin-singlefile";

export default defineConfig({
  base: "./",
  plugins: [viteSingleFile()],
  build: {
    outDir: "../src/cadder/studio/static",
    emptyOutDir: false,
    chunkSizeWarningLimit: 4000,
    rollupOptions: { input: "report.html" },
  },
});
