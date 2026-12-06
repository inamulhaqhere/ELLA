import { realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Windows can reach a folder through a different name than its real one (a
// subst drive, a junction, an OneDrive folder or the short 8.3 form). Vite
// then reads index.html under the real name but compares it against the name
// it was started with, and the html plugin tries to emit "../../../index.html".
// Pinning root to the resolved real path keeps both names identical.
const dir = fileURLToPath(new URL(".", import.meta.url));
let root = dir;
try {
  root = realpathSync.native(dir);
} catch {
  root = dir;
}

export default defineConfig({
  root,
  base: "./",
  plugins: [react(), tailwindcss()],
  server: {
    host: true,
    allowedHosts: true,
    proxy: {
      "/ws": { target: "ws://127.0.0.1:8000", ws: true },
      "/api": { target: "http://127.0.0.1:8000" },
      "/healthz": { target: "http://127.0.0.1:8000" },
    },
  },
  build: { outDir: "dist", sourcemap: false },
});
