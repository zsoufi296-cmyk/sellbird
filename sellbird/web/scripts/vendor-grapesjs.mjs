import { copyFile, cp, mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, '..');
const require = createRequire(import.meta.url);
const entrypoint = require.resolve('grapesjs');
const source = dirname(entrypoint);
const target = resolve(webRoot, 'vendor');
await mkdir(target, { recursive: true });
await mkdir(resolve(target, 'css'), { recursive: true });
await mkdir(resolve(target, 'fonts'), { recursive: true });
await copyFile(resolve(source, 'grapes.min.js'), resolve(target, 'grapes.min.js'));
await copyFile(resolve(source, 'css/grapes.min.css'), resolve(target, 'css/grapes.min.css'));
const jszipEntry = require.resolve('jszip');
const jszipRoot = dirname(dirname(jszipEntry));
await copyFile(resolve(jszipRoot, 'dist/jszip.min.js'), resolve(target, 'jszip.min.js'));
await cp(resolve(source, 'fonts'), resolve(target, 'fonts'), {recursive: true, force: true}).catch((error) => {
  if (error.code !== 'ENOENT') throw error;
});
console.log('Vendored GrapesJS browser assets into sellbird/web/vendor.');
