#!/usr/bin/env node
/* One command for the whole stack.
   dev  : FastAPI on 8000 + Vite HUD on 3000 (HMR, /ws proxied to the backend)
   prod : FastAPI alone on 3000, serving web/dist and /ws from one origin
*/
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const prod = process.argv.includes("--prod");
const py = join(root, ".venv", "bin", "python");
const uvicorn = join(root, ".venv", "bin", "uvicorn");

if (!existsSync(uvicorn)) {
  console.error("[ella] python env missing: run `uv venv .venv && .venv/bin/uv pip install -r server/requirements.txt`");
  process.exit(1);
}

const children = [];
const run = (cmd, args, opts) => {
  const c = spawn(cmd, args, { stdio: "inherit", cwd: root, ...opts });
  children.push(c);
  c.on("exit", (code) => {
    if (code && code !== 0) console.error(`[ella] ${cmd} exited ${code}`);
  });
  return c;
};

const backend = run(uvicorn, ["server.app:app", "--host", "127.0.0.1", "--port", prod ? "3000" : "8000"], {
  env: { ...process.env, ELLA_SERVE_DIST: prod ? "1" : "0" },
});

if (!prod) {
  run(join(root, "web", "node_modules", ".bin", "vite"), ["--host", "127.0.0.1", "--port", "3000", "--strictPort"], {
    cwd: join(root, "web"),
  });
}

const shutdown = () => {
  children.forEach((c) => c.kill("SIGTERM"));
  process.exit(0);
};
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
backend.on("exit", shutdown);
