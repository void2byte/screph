import { defineConfig } from 'vite';
import { copyFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const frontend = dirname(fileURLToPath(import.meta.url));
const output = resolve(frontend, '../terminal_assets');

export default defineConfig({
  base: './',
  plugins: [{
    name: 'terminal-license-notices',
    async closeBundle() {
      for (const [source, target] of [
        ['node_modules/@xterm/xterm/LICENSE', 'LICENSE.xterm.txt'],
        ['node_modules/@xterm/addon-fit/LICENSE', 'LICENSE.addon-fit.txt'],
        ['licenses/LICENSE.vscode.txt', 'LICENSE.vscode.txt'],
        ['licenses/LICENSES.md', 'LICENSES.md'],
      ]) {
        await copyFile(resolve(frontend, source), resolve(output, target));
      }
    },
  }],
  build: {
    outDir: '../terminal_assets',
    emptyOutDir: true,
    sourcemap: false,
    target: 'es2022',
    rollupOptions: {
      input: 'index.html',
      output: {
        entryFileNames: 'assets/terminal.js',
        assetFileNames: 'assets/[name][extname]',
      },
    },
  },
});
