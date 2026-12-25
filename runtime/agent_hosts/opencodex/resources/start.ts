// Validate with the pinned upstream schema before its CLI can repair a bad
// configuration into default providers. No account data or diagnostics printed.
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [packageRoot, port] = process.argv.slice(2);
try {
  const file = Bun.file(join(process.env.OPENCODEX_HOME!, "config.json"));
  if (file.size > 4 * 1024 * 1024) process.exit(78);
  const { validateConfigCandidate } = await import(pathToFileURL(join(packageRoot, "src/config.ts")).href);
  if (!validateConfigCandidate(await file.json()).ok) process.exit(78);
} catch {
  process.exit(78);
}
const cli = join(packageRoot, "src/cli/index.ts");
process.argv = [process.execPath, cli, "start", "--port", port];
await import(pathToFileURL(cli).href);
