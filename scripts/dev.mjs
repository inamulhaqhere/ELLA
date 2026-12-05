#!/usr/bin/env node
/* One command for the whole stack.
   dev  : FastAPI on 8000 + Vite HUD on 3000 (HMR, /ws proxied to the backend)
   prod : FastAPI alone on 3000, serving web/dist and /ws from one origin
   Works the same on Windows, macOS and Linux: the virtualenv layout differs
   (.venv\Scripts on Windows, .venv/bin everywhere else), so paths are built
   from process.platform rather than hard-coded.
*/
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const prod = process.argv.includes("--prod");
const win = process.platform === "win32";

const venv = join(root, ".venv", win ? "Scripts" : "bin");
const python = join(venv, win ? "python.exe" : "python");
const uvicorn = join(venv, win ? "uvicorn.exe" : "uvicorn");
const vite = join(root, "web", "node_modules", ".bin", win ? "vite.cmd" : "vite");

if (!existsSync(uvicorn)) {
  const fix = win
    ? "py -3.11 -m venv .venv && .venv\\Scripts\\python.exe -m pip install -r server\\requirements.txt"
    : "uv venv .venv && .venv/bin/uv pip install -r server/requirements.txt";
  console.error(`[ella] python env missing (${venv}).\n[ella] run: ${fix}`);
  process.exit(1);
}

const children = [];
/* Windows cannot spawn a .cmd without a shell; POSIX must not use one. */
const run = (cmd, args, opts) => {
  const c = spawn(cmd, args, { stdio: "inherit", cwd: root, shell: win, ...opts });
  children.push(c);
  c.on("exit", (code) => {
    if (code && code !== 0) console.error(`[ella] ${cmd} exited ${code}`);
  });
  return c;
};

console.log(`[ella] python ${python}`);
const backend = run(uvicorn, ["server.app:app", "--host", "127.0.0.1", "--port", prod ? "3000" : "8000"], {
  env: { ...process.env, ELLA_SERVE_DIST: prod ? "1" : "0" },
});

if (!prod) {
  if (!existsSync(vite)) {
    console.error("[ella] HUD deps missing: run `npm --prefix web install` first.");
  } else {
    run(vite, ["--host", "127.0.0.1", "--port", "3000", "--strictPort"], { cwd: join(root, "web") });
  }
}

const shutdown = () => {
  children.forEach((c) => c.kill());
  process.exit(0);
};
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
backend.on("exit", shutdown);
