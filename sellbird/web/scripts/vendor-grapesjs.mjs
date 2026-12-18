import { copyFile, mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, '..');
const require = createRequire(import.meta.url);
const packageJson = require.resolve('grapesjs/package.json');
const packageRoot = dirname(packageJson);
const source = resolve(packageRoot, 'dist');
const target = resolve(webRoot, 'vendor');
await mkdir(target, { recursive: true });
await copyFile(resolve(source, 'grapes.min.js'), resolve(target, 'grapes.min.js'));
await copyFile(resolve(source, 'css/grapes.min.css'), resolve(target, 'grapes.min.css'));
console.log('Vendored GrapesJS browser assets into sellbird/web/vendor.');
