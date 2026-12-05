#!/usr/bin/env node
/* Sign an update manifest with the owner's Ed25519 key.

   npm run sign:update -- --version 1.2.0 --file dist/ELLA_1.2.0_x64-setup.exe

   First run creates var/update_key.pem (private) and var/update_pubkey.txt
   (base64 public key — pin that value in ELLA_UPDATE_PUBKEY). The private key
   is never printed and never written into dist/.
*/
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

const args = process.argv.slice(2);
function arg(name, fallback = '') {
  const i = args.indexOf(`--${name}`);
  return i >= 0 && args[i + 1] ? args[i + 1] : fallback;
}

const version = arg('version') || JSON.parse(fs.readFileSync('package.json', 'utf8')).version;
const file = arg('file');
const out = arg('out', 'dist/update.json');
const baseUrl = arg('base', '');

if (!file || !fs.existsSync(file)) {
  console.error('missing --file <installer>');
  process.exit(2);
}

const keyPath = process.env.ELLA_UPDATE_KEY_FILE || 'var/update_key.pem';
const pubPath = process.env.ELLA_UPDATE_PUBKEY_FILE || 'var/update_pubkey.txt';

let privateKey;
fs.mkdirSync(path.dirname(keyPath), { recursive: true });
if (process.env.ELLA_UPDATE_KEY) {
  privateKey = crypto.createPrivateKey({ key: Buffer.from(process.env.ELLA_UPDATE_KEY, 'base64'), format: 'der', type: 'pkcs8' });
} else if (fs.existsSync(keyPath)) {
  privateKey = crypto.createPrivateKey(fs.readFileSync(keyPath));
} else {
  const pair = crypto.generateKeyPairSync('ed25519');
  privateKey = pair.privateKey;
  fs.writeFileSync(keyPath, privateKey.export({ type: 'pkcs8', format: 'pem' }), { mode: 0o600 });
  const raw = pair.publicKey.export({ type: 'spki', format: 'der' }).subarray(-32);
  fs.writeFileSync(pubPath, raw.toString('base64') + '\n');
  console.log(`created ${keyPath} and ${pubPath} — pin the public key, keep the private one safe`);
}

const pub = crypto.createPublicKey(privateKey);
const pubRaw = pub.export({ type: 'spki', format: 'der' }).subarray(-32);

const bytes = fs.readFileSync(file);
const sha256 = crypto.createHash('sha256').update(bytes).digest('hex');
const manifest = {
  version,
  published: new Date().toISOString(),
  notes: arg('notes', ''),
  platforms: {
    win: {
      url: baseUrl ? `${baseUrl.replace(/\/+$/, '')}/${path.basename(file)}` : path.basename(file),
      sha256,
      size: bytes.length,
    },
  },
};

const body = Buffer.from(JSON.stringify(manifest, Object.keys(manifest).sort()), 'utf8');
/* Canonical JSON: sorted keys, no whitespace — the same bytes the server rebuilds. */
function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map((k) => `${JSON.stringify(k)}:${canonical(value[k])}`).join(',')}}`;
  }
  return JSON.stringify(value);
}
const signed = Buffer.from(canonical(manifest), 'utf8');
const signature = crypto.sign(null, signed, privateKey).toString('base64');

fs.mkdirSync(path.dirname(out), { recursive: true });
fs.writeFileSync(out, JSON.stringify({ ...manifest, signature }, null, 2) + '\n');
console.log(`signed ${path.basename(file)} (${sha256.slice(0, 12)}…) → ${out}`);
console.log(`public key: ${pubRaw.toString('base64')}`);
