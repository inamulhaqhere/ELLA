import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";

const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) {
      c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    }
    t[i] = c >>> 0;
  }
  return t;
})();

function crc32(buf: Buffer): number {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

type ZipEntry = { name: string; data: Buffer };

function buildZip(entries: ZipEntry[]): Buffer {
  const localParts: Buffer[] = [];
  const centralParts: Buffer[] = [];
  let offset = 0;

  for (const entry of entries) {
    const nameBuf = Buffer.from(entry.name.replace(/\\/g, "/"), "utf8");
    const raw = entry.data;
    const deflated = zlib.deflateRawSync(raw, { level: 6 });
    const useDeflate = deflated.length < raw.length;
    const comp = useDeflate ? deflated : raw;
    const method = useDeflate ? 8 : 0;
    const crc = crc32(raw);

    const lh = Buffer.alloc(30);
    lh.writeUInt32LE(0x04034b50, 0);
    lh.writeUInt16LE(20, 4);
    lh.writeUInt16LE(0x0800, 6);
    lh.writeUInt16LE(method, 8);
    lh.writeUInt16LE(0x0000, 10);
    lh.writeUInt16LE(0x5886, 12);
    lh.writeUInt32LE(crc, 14);
    lh.writeUInt32LE(comp.length, 18);
    lh.writeUInt32LE(raw.length, 22);
    lh.writeUInt16LE(nameBuf.length, 26);
    lh.writeUInt16LE(0, 28);

    localParts.push(lh, nameBuf, comp);

    const cd = Buffer.alloc(46);
    cd.writeUInt32LE(0x02014b50, 0);
    cd.writeUInt16LE(20, 4);
    cd.writeUInt16LE(20, 6);
    cd.writeUInt16LE(0x0800, 8);
    cd.writeUInt16LE(method, 10);
    cd.writeUInt16LE(0x0000, 12);
    cd.writeUInt16LE(0x5886, 14);
    cd.writeUInt32LE(crc, 16);
    cd.writeUInt32LE(comp.length, 20);
    cd.writeUInt32LE(raw.length, 24);
    cd.writeUInt16LE(nameBuf.length, 28);
    cd.writeUInt16LE(0, 30);
    cd.writeUInt16LE(0, 32);
    cd.writeUInt16LE(0, 34);
    cd.writeUInt16LE(0, 36);
    cd.writeUInt32LE(0, 38);
    cd.writeUInt32LE(offset, 42);

    centralParts.push(cd, nameBuf);
    offset += lh.length + nameBuf.length + comp.length;
  }

  const cdBuf = Buffer.concat(centralParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(0, 4);
  eocd.writeUInt16LE(0, 6);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(cdBuf.length, 12);
  eocd.writeUInt32LE(offset, 16);
  eocd.writeUInt16LE(0, 20);

  return Buffer.concat([...localParts, cdBuf, eocd]);
}

const SKIP_DIRS = new Set(["node_modules", "dist", "var", ".git", ".aistudio", ".mlai", "windows"]);
const SKIP_FILES = new Set([".env", ".DS_Store", "tsconfig.tsbuildinfo"]);

function walkDir(dir: string, root: string, prefix: string, out: ZipEntry[]) {
  if (!fs.existsSync(dir)) return;
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    if (SKIP_DIRS.has(ent.name) || SKIP_FILES.has(ent.name)) continue;
    if (ent.name.endsWith(".sqlite") || ent.name.endsWith(".sqlite-wal") || ent.name.endsWith(".sqlite-shm")) continue;
    const full = path.join(dir, ent.name);
    const rel = path.relative(root, full).replace(/\\/g, "/");
    if (ent.isDirectory()) {
      walkDir(full, root, prefix, out);
    } else if (ent.isFile()) {
      out.push({ name: `${prefix}/${rel}`, data: fs.readFileSync(full) });
    }
  }
}

function toCrlf(buf: Buffer): Buffer {
  const s = buf.toString("utf8").replace(/\r\n/g, "\n").replace(/\n/g, "\r\n");
  return Buffer.from(s, "utf8");
}

let cachedBundle: { at: number; zip: Buffer } | null = null;

export function buildWindowsInstallerZip(root = process.cwd()): Buffer {
  if (cachedBundle && Date.now() - cachedBundle.at < 30_000) {
    return cachedBundle.zip;
  }

  const prefix = "ELLA-Windows";
  const entries: ZipEntry[] = [];

  const rootFiles = [
    "package.json",
    "package-lock.json",
    "server.ts",
    ".env.example",
    "index.html",
    "manifest.webmanifest",
    "sw.js",
    "README.md",
    "metadata.json",
  ];
  for (const f of rootFiles) {
    const fp = path.join(root, f);
    if (fs.existsSync(fp) && fs.statSync(fp).isFile()) {
      entries.push({ name: `${prefix}/${f}`, data: fs.readFileSync(fp) });
    }
  }

  for (const dir of ["server-lib", "web", "icons", "css", "js"]) {
    walkDir(path.join(root, dir), root, prefix, entries);
  }

  const winDir = path.join(root, "windows");
  if (fs.existsSync(winDir)) {
    for (const ent of fs.readdirSync(winDir, { withFileTypes: true })) {
      if (!ent.isFile()) continue;
      const raw = fs.readFileSync(path.join(winDir, ent.name));
      const data = /\.(bat|cmd|txt|ps1)$/i.test(ent.name) ? toCrlf(raw) : raw;
      entries.push({ name: `${prefix}/${ent.name}`, data });
    }
  }

  const zip = buildZip(entries);
  cachedBundle = { at: Date.now(), zip };
  return zip;
}
