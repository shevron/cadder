// cadder studio's front end. `npm run build` (or `make studio`) writes it into the Python
// package (cadder/src/cadder/studio/static, git-ignored), which `cadder studio` serves;
// `npm run dev` serves it with hot reload, the API proxied to a running `cadder studio`.
import { defineConfig } from "vite";

const studio = process.env.CADDER_STUDIO_URL ?? "http://127.0.0.1:8766";

export default defineConfig({
  base: "./",
  build: {
    outDir: "../src/cadder/studio/static",
    emptyOutDir: true,
    chunkSizeWarningLimit: 2000,
  },
  // ../design (the design tokens) is beside the app, outside its root
  server: { proxy: { "/api": studio }, fs: { allow: [".."] } },
});
