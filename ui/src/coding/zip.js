import { Zip, ZipDeflate } from 'fflate';

// Left out before anything leaves the computer. The server checks again.
const SKIP = new Set(['.git', 'node_modules', '.venv', 'venv', '__pycache__', '.DS_Store', '.next', '.gradle', '.tox', '.mypy_cache', '.pytest_cache']);
const SECRET = /^(\.env(\..+)?|.+\.(pem|key|p12|pfx)|id_(rsa|dsa|ecdsa|ed25519)|\.netrc|\.pypirc|\.npmrc|credentials\.json)$/;
const EXAMPLE = /^\.env\.(example|sample|template)$/;
const LIMIT = 100 * 1024 * 1024;
const TOO_BIG = 'That is over 100 MB zipped. Choose a smaller folder, or leave out datasets and build output.';

export const skipped = (path) => path.split('/').some((part) => SKIP.has(part)) || (SECRET.test(path.split('/').pop()) && !EXAMPLE.test(path.split('/').pop()));

/** One ZIP from [{ path, file }], made in small steps so that the page stays usable. */
export async function pack(entries, onProgress) {
  const chunks = [];
  let size = 0;
  let failed = null;
  const zip = new Zip((error, chunk) => { failed = failed || error; if (chunk) { chunks.push(chunk); size += chunk.length; } });
  for (let i = 0; i < entries.length; i += 1) {
    const { path, file } = entries[i];
    if (file.size > LIMIT) throw new Error(`${path} is over 100 MB. Leave it out and try again.`);
    const entry = new ZipDeflate(path, { level: 6 });
    zip.add(entry);
    entry.push(new Uint8Array(await file.arrayBuffer()), true);
    if (failed) throw failed;
    if (size > LIMIT) throw new Error(TOO_BIG);
    if (i % 25 === 0) { onProgress?.(i / entries.length); await new Promise((r) => { setTimeout(r); }); }
  }
  zip.end();
  return new Blob(chunks, { type: 'application/zip' });
}

/** The files of a dropped folder. The browser hands them out in batches. */
export async function readDropped(items) {
  const found = [];
  const walk = async (entry, prefix) => {
    const path = prefix + entry.name;
    if (skipped(path)) return;
    if (entry.isFile) {
      found.push({ path, file: await new Promise((ok, no) => { entry.file(ok, no); }) });
      return;
    }
    const reader = entry.createReader();
    for (;;) {
      const batch = await new Promise((ok, no) => { reader.readEntries(ok, no); });
      if (!batch.length) return;
      for (const child of batch) await walk(child, `${path}/`);
    }
  };
  // Every entry has to be taken before the first wait, or the browser forgets them.
  const roots = [...items].map((item) => item.webkitGetAsEntry?.()).filter(Boolean);
  for (const root of roots) await walk(root, '');
  return found;
}
