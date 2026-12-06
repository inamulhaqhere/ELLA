import { execFile } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
import { chat, configured, parseJson } from "./providers.ts";

const execFileAsync = promisify(execFile);
const ROOT = process.cwd();
const UPGRADES_DIR = path.join(ROOT, "var", "upgrades");
const HISTORY_FILE = path.join(UPGRADES_DIR, "history.json");

export type UpgradeEdit = {
  path: string;
  search?: string;
  replace?: string;
  content?: string;
};

export type UpgradeRecord = {
  id: string;
  goal: string;
  summary: string;
  files: string[];
  status: "applied" | "reverted" | "failed" | "dry_run";
  verified: boolean;
  verify_output: string;
  needs_restart: boolean;
  error?: string;
  created_at: number;
};

type BackupEntry = {
  path: string;
  existed: boolean;
  content: string;
};

const ALLOWED_EXACT = new Set([
  "server.ts",
  "web/index.html",
]);

const ALLOWED_EXTENSIONS = new Set([".ts", ".tsx", ".css", ".html"]);

export function isAllowedUpgradePath(relPath: string): boolean {
  const norm = relPath.replace(/\\/g, "/").replace(/^\/+/, "").trim();
  if (!norm || norm.includes("..") || norm.startsWith(".")) return false;
  if (norm.startsWith("var/") || norm.startsWith("node_modules/") || norm.startsWith("windows/") || norm.startsWith("web/dist/")) {
    return false;
  }
  if (norm.includes("keys.json") || norm.includes(".env")) return false;
  const resolved = path.resolve(ROOT, norm);
  if (!resolved.startsWith(ROOT + path.sep) && resolved !== ROOT) return false;
  if (ALLOWED_EXACT.has(norm)) return true;
  const ext = path.extname(norm).toLowerCase();
  if (!ALLOWED_EXTENSIONS.has(ext)) return false;
  return norm.startsWith("server-lib/") || norm.startsWith("web/src/");
}

export function listEditableFiles(): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    if (!fs.existsSync(dir)) return;
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      const rel = path.relative(ROOT, full).replace(/\\/g, "/");
      if (entry.isDirectory()) {
        if (["node_modules", ".git", "var", "dist", "windows"].includes(entry.name)) continue;
        walk(full);
      } else if (isAllowedUpgradePath(rel)) {
        out.push(rel);
      }
    }
  };
  if (fs.existsSync(path.join(ROOT, "server.ts"))) out.push("server.ts");
  if (fs.existsSync(path.join(ROOT, "web", "index.html"))) out.push("web/index.html");
  walk(path.join(ROOT, "server-lib"));
  walk(path.join(ROOT, "web", "src"));
  return [...new Set(out)].sort();
}

function readHistory(): UpgradeRecord[] {
  try {
    if (!fs.existsSync(HISTORY_FILE)) return [];
    const data = JSON.parse(fs.readFileSync(HISTORY_FILE, "utf-8"));
    return Array.isArray(data) ? data : [];
  } catch {
    return [];
  }
}

function writeHistory(items: UpgradeRecord[]): void {
  fs.mkdirSync(UPGRADES_DIR, { recursive: true });
  fs.writeFileSync(HISTORY_FILE, JSON.stringify(items.slice(-50), null, 2), "utf-8");
}

export function listUpgrades(): UpgradeRecord[] {
  return readHistory().slice().reverse();
}

function selectRelevantFiles(goal: string, allFiles: string[]): string[] {
  const q = goal.toLowerCase();
  const scores = new Map<string, number>();
  for (const f of allFiles) scores.set(f, 0);

  const bump = (pattern: RegExp, weight: number) => {
    for (const f of allFiles) {
      if (pattern.test(f.toLowerCase())) scores.set(f, (scores.get(f) ?? 0) + weight);
    }
  };

  if (/\b(persona|personality|tone|prompt|urdu|hindi|language|style|greet|name|behavior|habit|speak)\b/.test(q)) {
    bump(/persona|server\.ts/, 10);
  }
  if (/\b(weather|search|internet|web|news|city|time|fact|browse|google)\b/.test(q)) {
    bump(/web\.ts|research\.ts|server\.ts/, 10);
  }
  if (/\b(voice|tts|elevenlabs|gemini|audio|mic|listen|speech|stt)\b/.test(q)) {
    bump(/tts\.ts|stt\.ts|voice\.ts/, 10);
  }
  if (/\b(ui|hud|button|color|theme|orb|topbar|drawer|systems|widget|panel|css|layout)\b/.test(q)) {
    bump(/app\.tsx|topbar\.tsx|telemetry\.tsx|systems\.tsx|index\.css|orb\.tsx/, 10);
  }
  if (/\b(agent|helper|tool|command|route|api|endpoint|self[- ]?upgrade)\b/.test(q)) {
    bump(/agents\.ts|server\.ts|selfupgrade\.ts/, 10);
  }

  // Always include key core entry files at baseline weight so ELLA understands contracts
  bump(/persona\.ts$/, 3);
  bump(/server\.ts$/, 2);
  bump(/web\.ts$/, 2);

  return [...allFiles]
    .sort((a, b) => (scores.get(b) ?? 0) - (scores.get(a) ?? 0))
    .slice(0, 6);
}

async function runVerification(): Promise<{ ok: boolean; output: string }> {
  const npxCmd = process.platform === "win32" ? "npx.cmd" : "npx";
  const logs: string[] = [];
  try {
    await execFileAsync(npxCmd, ["tsc", "-p", "web/tsconfig.json", "--noEmit"], {
      cwd: ROOT,
      timeout: 35_000,
    });
    logs.push("web tsc: ok");
  } catch (err: unknown) {
    const e = err as { stdout?: string; stderr?: string; message?: string };
    return {
      ok: false,
      output: `web tsc failed:\n${(e.stdout || e.stderr || e.message || "").slice(0, 1400)}`,
    };
  }

  const serverFiles = ["server.ts", ...listEditableFiles().filter((f) => f.startsWith("server-lib/"))];
  try {
    await execFileAsync(
      npxCmd,
      [
        "tsc",
        "--noEmit",
        "--target",
        "ES2022",
        "--module",
        "nodenext",
        "--moduleResolution",
        "nodenext",
        "--allowImportingTsExtensions",
        "--skipLibCheck",
        "--esModuleInterop",
        ...serverFiles,
      ],
      { cwd: ROOT, timeout: 35_000 }
    );
    logs.push("server tsc: ok");
  } catch (err: unknown) {
    const e = err as { stdout?: string; stderr?: string; message?: string };
    return {
      ok: false,
      output: `server tsc failed:\n${(e.stdout || e.stderr || e.message || "").slice(0, 1400)}`,
    };
  }

  return { ok: true, output: logs.join(" · ") };
}

function restoreBackup(backups: BackupEntry[]): void {
  for (const b of backups) {
    const full = path.resolve(ROOT, b.path);
    if (!b.existed) {
      if (fs.existsSync(full)) fs.unlinkSync(full);
    } else {
      fs.mkdirSync(path.dirname(full), { recursive: true });
      fs.writeFileSync(full, b.content, "utf-8");
    }
  }
}

export async function revertUpgrade(id: string): Promise<{ ok: boolean; detail: string; files?: string[] }> {
  const backupFile = path.join(UPGRADES_DIR, id, "backup.json");
  if (!fs.existsSync(backupFile)) {
    return { ok: false, detail: `no backup found for upgrade ${id}` };
  }
  const backups = JSON.parse(fs.readFileSync(backupFile, "utf-8")) as BackupEntry[];
  restoreBackup(backups);
  const hist = readHistory().map((h) => (h.id === id ? { ...h, status: "reverted" as const } : h));
  writeHistory(hist);
  return {
    ok: true,
    detail: `reverted upgrade ${id} cleanly`,
    files: backups.map((b) => b.path),
  };
}

export async function proposeAndApplyUpgrade(
  goal: string,
  opts: { dryRun?: boolean } = {}
): Promise<UpgradeRecord> {
  const cleanGoal = goal.trim().slice(0, 1500);
  const id = `upg-${Date.now().toString(36)}-${Math.random().toString(16).slice(2, 6)}`;
  const created_at = Date.now() / 1000;

  if (!cleanGoal) {
    throw new Error("upgrade goal cannot be empty");
  }
  if (!configured()) {
    throw new Error("no brain key configured — add Gemini/Claude/OpenAI key in SYSTEMS › KEYS");
  }

  const allFiles = listEditableFiles();
  const focusFiles = selectRelevantFiles(cleanGoal, allFiles);

  const fileContext = focusFiles
    .map((rel) => {
      const full = path.resolve(ROOT, rel);
      const raw = fs.existsSync(full) ? fs.readFileSync(full, "utf-8") : "";
      const clipped = raw.length > 9000 ? `${raw.slice(0, 9000)}\n/* ... truncated (${raw.length} chars) ... */` : raw;
      return `=== FILE: ${rel} ===\n${clipped}`;
    })
    .join("\n\n");

  const system = `You are ELLA's self-upgrade engineering module.
You safely modify ELLA's own TypeScript/React codebase to implement the user's upgrade request.
Rules:
1. Only edit allowlisted source files: ${allFiles.join(", ")} (or create new modules under server-lib/ or web/src/components/). Never touch var/, .env, keys.json, or node_modules/.
2. Prefer small, surgical search-and-replace patches: { "path": "...", "search": "<exact substring>", "replace": "<new text>" }.
   Only use { "path": "...", "content": "<full file>" } when creating a new file or rewriting a small file completely.
3. Preserve all TypeScript types, imports (use .ts extension inside server-lib/ & server.ts imports), and existing functionality.
4. Reply ONLY with valid JSON:
{
  "summary": "1-2 sentence plain summary of what was upgraded",
  "edits": [
    { "path": "server-lib/...", "search": "...", "replace": "..." }
  ]
}`;

  const reply = await chat(
    [
      { role: "system", content: system },
      {
        role: "user",
        content: `Upgrade Goal:\n${cleanGoal}\n\nAll editable files:\n${allFiles.join("\n")}\n\nRelevant source files:\n${fileContext}`,
      },
    ],
    { jsonMode: true, maxTokens: 3200, thinking: "medium" }
  );

  if (!reply || !reply.text) {
    throw new Error(reply?.attempts?.join("; ") || "brain failed to generate upgrade patch");
  }

  const parsed = parseJson(reply.text) as { summary?: string; edits?: UpgradeEdit[] } | null;
  const summary = String(parsed?.summary || cleanGoal).trim();
  const edits = Array.isArray(parsed?.edits) ? parsed!.edits : [];

  if (edits.length === 0) {
    const rec: UpgradeRecord = {
      id,
      goal: cleanGoal,
      summary: summary || "No code edits were proposed.",
      files: [],
      status: "failed",
      verified: false,
      verify_output: "Model returned zero edits.",
      needs_restart: false,
      error: "no code edits proposed",
      created_at,
    };
    writeHistory([...readHistory(), rec]);
    return rec;
  }

  for (const ed of edits) {
    if (!ed?.path || !isAllowedUpgradePath(ed.path)) {
      throw new Error(`unsafe or disallowed upgrade path rejected: ${String(ed?.path || "")}`);
    }
  }

  const touchedFiles = [...new Set(edits.map((e) => e.path.replace(/\\/g, "/").replace(/^\/+/, "")))];

  if (opts.dryRun) {
    const rec: UpgradeRecord = {
      id,
      goal: cleanGoal,
      summary,
      files: touchedFiles,
      status: "dry_run",
      verified: false,
      verify_output: "Dry run only — not written to disk.",
      needs_restart: touchedFiles.some((f) => f === "server.ts" || f.startsWith("server-lib/")),
      created_at,
    };
    return rec;
  }

  // Backup originals before writing
  const backups: BackupEntry[] = [];
  const seenBackup = new Set<string>();
  for (const rel of touchedFiles) {
    if (seenBackup.has(rel)) continue;
    seenBackup.add(rel);
    const full = path.resolve(ROOT, rel);
    const existed = fs.existsSync(full);
    backups.push({
      path: rel,
      existed,
      content: existed ? fs.readFileSync(full, "utf-8") : "",
    });
  }

  const upgradeFolder = path.join(UPGRADES_DIR, id);
  fs.mkdirSync(upgradeFolder, { recursive: true });
  fs.writeFileSync(path.join(upgradeFolder, "backup.json"), JSON.stringify(backups, null, 2), "utf-8");

  try {
    for (const ed of edits) {
      const rel = ed.path.replace(/\\/g, "/").replace(/^\/+/, "");
      const full = path.resolve(ROOT, rel);
      fs.mkdirSync(path.dirname(full), { recursive: true });
      if (typeof ed.content === "string") {
        fs.writeFileSync(full, ed.content, "utf-8");
      } else if (typeof ed.search === "string" && typeof ed.replace === "string") {
        if (!fs.existsSync(full)) {
          throw new Error(`target file missing for search/replace: ${rel}`);
        }
        const cur = fs.readFileSync(full, "utf-8");
        if (!cur.includes(ed.search)) {
          throw new Error(`search block not found in ${rel}`);
        }
        fs.writeFileSync(full, cur.replace(ed.search, ed.replace), "utf-8");
      } else {
        throw new Error(`invalid edit entry for ${rel}`);
      }
    }
  } catch (applyErr) {
    restoreBackup(backups);
    const msg = applyErr instanceof Error ? applyErr.message : String(applyErr);
    const rec: UpgradeRecord = {
      id,
      goal: cleanGoal,
      summary,
      files: touchedFiles,
      status: "failed",
      verified: false,
      verify_output: `Patch failed before build check; rolled back automatically: ${msg}`,
      needs_restart: false,
      error: msg,
      created_at,
    };
    writeHistory([...readHistory(), rec]);
    return rec;
  }

  // Verify TypeScript compilation on both frontend & backend; auto-revert if anything breaks!
  const verify = await runVerification();
  if (!verify.ok) {
    restoreBackup(backups);
    const rec: UpgradeRecord = {
      id,
      goal: cleanGoal,
      summary,
      files: touchedFiles,
      status: "failed",
      verified: false,
      verify_output: `Auto-reverted because verification failed:\n${verify.output}`,
      needs_restart: false,
      error: "TypeScript verification failed; safely rolled back.",
      created_at,
    };
    writeHistory([...readHistory(), rec]);
    return rec;
  }

  const needs_restart = touchedFiles.some((f) => f === "server.ts" || f.startsWith("server-lib/"));
  const rec: UpgradeRecord = {
    id,
    goal: cleanGoal,
    summary,
    files: touchedFiles,
    status: "applied",
    verified: true,
    verify_output: verify.output,
    needs_restart,
    created_at,
  };
  writeHistory([...readHistory(), rec]);
  return rec;
}
