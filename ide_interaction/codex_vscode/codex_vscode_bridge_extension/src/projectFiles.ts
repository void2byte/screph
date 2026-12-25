import { promises as fs } from "fs";
import * as path from "path";
import { createHash } from "crypto";

const CATEGORIES = ["project_document", "images", "cv_results", "cv_code", "guides", "models", "runtime", "task_context"];
const exact = (value: any, keys: string[]): boolean => Boolean(value && typeof value === "object" && !Array.isArray(value)
  && Object.keys(value).length === keys.length && keys.every(key => Object.prototype.hasOwnProperty.call(value, key)));
const key = (value: string): string => process.platform === "win32" ? path.resolve(value).toLowerCase() : path.resolve(value);
const inside = (root: string, file: string): boolean => {
  const relative = path.relative(root, file);
  return !path.isAbsolute(relative) && relative !== ".." && !relative.startsWith(`..${path.sep}`);
};
const portable = (ref: any): boolean => typeof ref === "string" && Boolean(ref) && !/[\\:]/.test(ref)
  && !path.isAbsolute(ref) && !ref.split("/").some(part => ["", ".", ".."].includes(part));
const digest = (bytes: Buffer): string => `sha256:${createHash("sha256").update(bytes).digest("hex")}`;

function policy(value: any): string[] {
  if (!exact(value, ["copy_categories"]) || !Array.isArray(value.copy_categories)
      || value.copy_categories.some((item: any) => !CATEGORIES.includes(item))
      || new Set(value.copy_categories).size !== value.copy_categories.length) {
    throw new Error("Invalid project file policy");
  }
  return CATEGORIES.filter(item => value.copy_categories.includes(item));
}
function contract(value: any): void {
  if (!exact(value, ["policy", "roots", "refs"]) || !Array.isArray(value.roots)
      || value.roots.some((root: any) => typeof root !== "string" || !path.isAbsolute(root))
      || new Set(value.roots.map(key)).size !== value.roots.length
      || !value.refs || typeof value.refs !== "object" || Array.isArray(value.refs)) {
    throw new Error("Invalid project source contract");
  }
  const copied = policy(value.policy);
  if (!copied.includes("project_document") && !Object.prototype.hasOwnProperty.call(value.refs, "canonical")) {
    throw new Error("Original project document requires its owner reference");
  }
  for (const [id, record] of Object.entries(value.refs) as [string, any][]) {
    if (!(id === "canonical" || /^res_[0-9a-f]{24}$/.test(id)) || !exact(record, ["root", "ref"])
        || !Number.isSafeInteger(record.root) || record.root < 0 || record.root >= value.roots.length || !portable(record.ref)) {
      throw new Error("Invalid project source reference");
    }
  }
}

export async function secureProjectFile(root: string, file: string): Promise<string> {
  const absoluteRoot = path.resolve(root);
  const absoluteFile = path.resolve(file);
  if (!inside(absoluteRoot, absoluteFile)) { throw new Error("File escapes its owner root"); }
  const [realRoot, realFile, stats] = await Promise.all([fs.realpath(absoluteRoot), fs.realpath(absoluteFile), fs.lstat(absoluteFile)]);
  if (!stats.isFile() || stats.isSymbolicLink() || !inside(realRoot, realFile)
      || key(realRoot) !== key(absoluteRoot) || key(realFile) !== key(absoluteFile)) {
    throw new Error("Project file is not a regular owner-bound file");
  }
  return realFile;
}

export async function loadProjectFiles(handoff: {
  workspace: string; bundle_path: string; bundle_sha256_bytes: string; manifest_sha256_bytes: string;
}): Promise<{
  bundle: any; manifest: any; sourcePaths: Set<string>;
  resolve: (ref: string) => Promise<string>;
}> {
  const root = path.dirname(path.resolve(handoff.bundle_path));
  const read = async (file: string, limit: number): Promise<Buffer> => {
    const safe = await secureProjectFile(handoff.workspace, file);
    const before = await fs.stat(safe);
    if (before.size > limit) { throw new Error("Project metadata exceeds its document limit"); }
    const bytes = await fs.readFile(safe);
    const after = await fs.stat(safe);
    if (bytes.length !== before.size || before.ino !== after.ino || before.mtimeMs !== after.mtimeMs || before.size !== after.size) {
      throw new Error("Project metadata changed while reading");
    }
    return bytes;
  };
  const bundleBytes = await read(handoff.bundle_path, 16 * 1024 * 1024);
  if (digest(bundleBytes) !== handoff.bundle_sha256_bytes) { throw new Error("Transport digest changed"); }
  const bundle = JSON.parse(bundleBytes.toString("utf8"));
  const manifestBytes = await read(path.join(root, "generation_manifest.json"), 4 * 1024 * 1024);
  if (digest(manifestBytes) !== handoff.manifest_sha256_bytes || bundle.manifest_sha256_bytes !== handoff.manifest_sha256_bytes) {
    throw new Error("Generation manifest digest changed");
  }
  const manifest = JSON.parse(manifestBytes.toString("utf8"));
  contract(manifest.project_files); contract(bundle.project_files);
  const chosen = JSON.stringify(policy(bundle.project_file_policy));
  if (JSON.stringify(policy(manifest.project_files.policy)) !== chosen || JSON.stringify(policy(bundle.project_files.policy)) !== chosen) {
    throw new Error("Project file policies disagree");
  }
  const source = async (files: any, id: string): Promise<string> => {
    if (!Object.prototype.hasOwnProperty.call(files.refs, id)) { throw new Error("Project source reference was not issued"); }
    const record = files.refs[id];
    const ownerRoot = files.roots[record.root];
    return secureProjectFile(ownerRoot, path.resolve(ownerRoot, record.ref));
  };
  const sourcePaths = new Set<string>();
  for (const id of Object.keys(bundle.project_files.refs)) {
    const selected = await source(bundle.project_files, id);
    sourcePaths.add(key(selected));
    if (Object.prototype.hasOwnProperty.call(manifest.project_files.refs, id)) {
      if (key(await source(manifest.project_files, id)) !== key(selected)) { throw new Error("Generation source reference was redirected"); }
    } else if (!Array.isArray(bundle.resources) || !bundle.resources.some((item: any) => item.resource_id === id && item.source_file === true)) {
      throw new Error("Delivery source is not a declared project resource");
    }
  }
  if (Object.keys(manifest.project_files.refs).some(id => !Object.prototype.hasOwnProperty.call(bundle.project_files.refs, id))) {
    throw new Error("Generation source reference is missing");
  }
  return {bundle, manifest, sourcePaths, resolve: async (ref: string): Promise<string> => {
    if (!portable(ref)) { throw new Error("Unsafe delivery reference"); }
    return ref.startsWith("sources/") ? source(bundle.project_files, ref.slice(8)) : secureProjectFile(root, path.resolve(root, ref));
  }};
}

export function projectPathKey(file: string): string { return key(file); }
