/* ELLA · build — one command that produces dist/: the static app at / and the
   React HUD at /hud/. Runs identically on a laptop (Windows, macOS, Linux) and
   on a CI builder where only the root install happens. */
import { execSync } from 'node:child_process';
import { cpSync, existsSync, mkdirSync, rmSync } from 'node:fs';

const run = (cmd) => execSync(cmd, { stdio: 'inherit' });

run('npm --prefix web install --no-audit --no-fund');
run('npm --prefix web run build');

rmSync('dist', { recursive: true, force: true });
mkdirSync('dist/hud', { recursive: true });
for (const file of ['index.html', 'manifest.webmanifest', 'sw.js']) {
  if (existsSync(file)) cpSync(file, `dist/${file}`);
}
for (const dir of ['css', 'js', 'icons']) cpSync(dir, `dist/${dir}`, { recursive: true });
cpSync('web/dist', 'dist/hud', { recursive: true });

console.log('dist ready: / (static app) and /hud (React HUD)');
