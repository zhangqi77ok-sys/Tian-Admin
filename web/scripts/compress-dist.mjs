import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { extname, join, relative } from 'node:path';
import { brotliCompressSync, constants, gzipSync } from 'node:zlib';

const DIST_DIR = join(process.cwd(), 'dist');
const COMPRESSIBLE_EXTS = new Set(['.js', '.css', '.html', '.svg', '.json']);

function walkFiles(dir) {
  const results = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const stat = statSync(full);
    if (stat.isDirectory()) {
      results.push(...walkFiles(full));
    } else if (COMPRESSIBLE_EXTS.has(extname(entry))) {
      results.push(full);
    }
  }
  return results;
}

function fmtKb(bytes) {
  return `${(bytes / 1024).toFixed(2)} kB`;
}

const files = walkFiles(DIST_DIR).sort();
let totalRaw = 0;
let totalGzip = 0;
let totalBrotli = 0;

console.log('\n[compress-dist] Pre-compressing production assets (.gz + .br):');
console.log(
  'File'.padEnd(48) +
    'Raw'.padStart(11) +
    'Gzip'.padStart(11) +
    'Brotli'.padStart(11) +
    'BR Save'.padStart(10)
);
console.log('-'.repeat(91));

for (const file of files) {
  const raw = readFileSync(file);
  const gz = gzipSync(raw, { level: 9 });
  const br = brotliCompressSync(raw, {
    params: {
      [constants.BROTLI_PARAM_QUALITY]: 11,
      [constants.BROTLI_PARAM_MODE]: constants.BROTLI_MODE_TEXT,
    },
  });

  writeFileSync(`${file}.gz`, gz);
  writeFileSync(`${file}.br`, br);

  totalRaw += raw.length;
  totalGzip += gz.length;
  totalBrotli += br.length;

  const rel = relative(DIST_DIR, file).replace(/\\/g, '/');
  const savePct = raw.length > 0 ? (((raw.length - br.length) / raw.length) * 100).toFixed(1) : '0.0';
  console.log(
    rel.padEnd(48) +
      fmtKb(raw.length).padStart(11) +
      fmtKb(gz.length).padStart(11) +
      fmtKb(br.length).padStart(11) +
      `${savePct}%`.padStart(10)
  );
}

console.log('-'.repeat(91));
const totalSave =
  totalRaw > 0 ? (((totalRaw - totalBrotli) / totalRaw) * 100).toFixed(1) : '0.0';
console.log(
  `TOTAL (${files.length} files)`.padEnd(48) +
    fmtKb(totalRaw).padStart(11) +
    fmtKb(totalGzip).padStart(11) +
    fmtKb(totalBrotli).padStart(11) +
    `${totalSave}%`.padStart(10)
);
console.log('');
