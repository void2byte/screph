import { existsSync, mkdirSync, rmSync } from "node:fs";
import { dirname, isAbsolute, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const outputRoot = resolve(here, "..", "..", "monaco_assets");
const generatedTargets = [
  resolve(outputRoot, "assets"),
  resolve(outputRoot, "index.html"),
];

function assertInsideOutputRoot(target) {
  const rel = relative(outputRoot, target);
  if (rel.startsWith("..") || isAbsolute(rel)) {
    throw new Error(`Refusing to clean outside Monaco assets root: ${target}`);
  }
}

mkdirSync(outputRoot, { recursive: true });
for (const target of generatedTargets) {
  assertInsideOutputRoot(target);
  if (existsSync(target)) {
    rmSync(target, { recursive: true, force: true });
  }
}
