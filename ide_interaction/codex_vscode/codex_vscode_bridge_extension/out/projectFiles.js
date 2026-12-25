"use strict";
var __createBinding = (this && this.__createBinding) || (Object.create ? (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    var desc = Object.getOwnPropertyDescriptor(m, k);
    if (!desc || ("get" in desc ? !m.__esModule : desc.writable || desc.configurable)) {
      desc = { enumerable: true, get: function() { return m[k]; } };
    }
    Object.defineProperty(o, k2, desc);
}) : (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    o[k2] = m[k];
}));
var __setModuleDefault = (this && this.__setModuleDefault) || (Object.create ? (function(o, v) {
    Object.defineProperty(o, "default", { enumerable: true, value: v });
}) : function(o, v) {
    o["default"] = v;
});
var __importStar = (this && this.__importStar) || (function () {
    var ownKeys = function(o) {
        ownKeys = Object.getOwnPropertyNames || function (o) {
            var ar = [];
            for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) ar[ar.length] = k;
            return ar;
        };
        return ownKeys(o);
    };
    return function (mod) {
        if (mod && mod.__esModule) return mod;
        var result = {};
        if (mod != null) for (var k = ownKeys(mod), i = 0; i < k.length; i++) if (k[i] !== "default") __createBinding(result, mod, k[i]);
        __setModuleDefault(result, mod);
        return result;
    };
})();
Object.defineProperty(exports, "__esModule", { value: true });
exports.secureProjectFile = secureProjectFile;
exports.loadProjectFiles = loadProjectFiles;
exports.projectPathKey = projectPathKey;
const fs_1 = require("fs");
const path = __importStar(require("path"));
const crypto_1 = require("crypto");
const CATEGORIES = ["project_document", "images", "cv_results", "cv_code", "guides", "models", "runtime", "task_context"];
const exact = (value, keys) => Boolean(value && typeof value === "object" && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.prototype.hasOwnProperty.call(value, key)));
const key = (value) => process.platform === "win32" ? path.resolve(value).toLowerCase() : path.resolve(value);
const inside = (root, file) => {
    const relative = path.relative(root, file);
    return !path.isAbsolute(relative) && relative !== ".." && !relative.startsWith(`..${path.sep}`);
};
const portable = (ref) => typeof ref === "string" && Boolean(ref) && !/[\\:]/.test(ref)
    && !path.isAbsolute(ref) && !ref.split("/").some(part => ["", ".", ".."].includes(part));
const digest = (bytes) => `sha256:${(0, crypto_1.createHash)("sha256").update(bytes).digest("hex")}`;
function policy(value) {
    if (!exact(value, ["copy_categories"]) || !Array.isArray(value.copy_categories)
        || value.copy_categories.some((item) => !CATEGORIES.includes(item))
        || new Set(value.copy_categories).size !== value.copy_categories.length) {
        throw new Error("Invalid project file policy");
    }
    return CATEGORIES.filter(item => value.copy_categories.includes(item));
}
function contract(value) {
    if (!exact(value, ["policy", "roots", "refs"]) || !Array.isArray(value.roots)
        || value.roots.some((root) => typeof root !== "string" || !path.isAbsolute(root))
        || new Set(value.roots.map(key)).size !== value.roots.length
        || !value.refs || typeof value.refs !== "object" || Array.isArray(value.refs)) {
        throw new Error("Invalid project source contract");
    }
    const copied = policy(value.policy);
    if (!copied.includes("project_document") && !Object.prototype.hasOwnProperty.call(value.refs, "canonical")) {
        throw new Error("Original project document requires its owner reference");
    }
    for (const [id, record] of Object.entries(value.refs)) {
        if (!(id === "canonical" || /^res_[0-9a-f]{24}$/.test(id)) || !exact(record, ["root", "ref"])
            || !Number.isSafeInteger(record.root) || record.root < 0 || record.root >= value.roots.length || !portable(record.ref)) {
            throw new Error("Invalid project source reference");
        }
    }
}
async function secureProjectFile(root, file) {
    const absoluteRoot = path.resolve(root);
    const absoluteFile = path.resolve(file);
    if (!inside(absoluteRoot, absoluteFile)) {
        throw new Error("File escapes its owner root");
    }
    const [realRoot, realFile, stats] = await Promise.all([fs_1.promises.realpath(absoluteRoot), fs_1.promises.realpath(absoluteFile), fs_1.promises.lstat(absoluteFile)]);
    if (!stats.isFile() || stats.isSymbolicLink() || !inside(realRoot, realFile)
        || key(realRoot) !== key(absoluteRoot) || key(realFile) !== key(absoluteFile)) {
        throw new Error("Project file is not a regular owner-bound file");
    }
    return realFile;
}
async function loadProjectFiles(handoff) {
    const root = path.dirname(path.resolve(handoff.bundle_path));
    const read = async (file, limit) => {
        const safe = await secureProjectFile(handoff.workspace, file);
        const before = await fs_1.promises.stat(safe);
        if (before.size > limit) {
            throw new Error("Project metadata exceeds its document limit");
        }
        const bytes = await fs_1.promises.readFile(safe);
        const after = await fs_1.promises.stat(safe);
        if (bytes.length !== before.size || before.ino !== after.ino || before.mtimeMs !== after.mtimeMs || before.size !== after.size) {
            throw new Error("Project metadata changed while reading");
        }
        return bytes;
    };
    const bundleBytes = await read(handoff.bundle_path, 16 * 1024 * 1024);
    if (digest(bundleBytes) !== handoff.bundle_sha256_bytes) {
        throw new Error("Transport digest changed");
    }
    const bundle = JSON.parse(bundleBytes.toString("utf8"));
    const manifestBytes = await read(path.join(root, "generation_manifest.json"), 4 * 1024 * 1024);
    if (digest(manifestBytes) !== handoff.manifest_sha256_bytes || bundle.manifest_sha256_bytes !== handoff.manifest_sha256_bytes) {
        throw new Error("Generation manifest digest changed");
    }
    const manifest = JSON.parse(manifestBytes.toString("utf8"));
    contract(manifest.project_files);
    contract(bundle.project_files);
    const chosen = JSON.stringify(policy(bundle.project_file_policy));
    if (JSON.stringify(policy(manifest.project_files.policy)) !== chosen || JSON.stringify(policy(bundle.project_files.policy)) !== chosen) {
        throw new Error("Project file policies disagree");
    }
    const source = async (files, id) => {
        if (!Object.prototype.hasOwnProperty.call(files.refs, id)) {
            throw new Error("Project source reference was not issued");
        }
        const record = files.refs[id];
        const ownerRoot = files.roots[record.root];
        return secureProjectFile(ownerRoot, path.resolve(ownerRoot, record.ref));
    };
    const sourcePaths = new Set();
    for (const id of Object.keys(bundle.project_files.refs)) {
        const selected = await source(bundle.project_files, id);
        sourcePaths.add(key(selected));
        if (Object.prototype.hasOwnProperty.call(manifest.project_files.refs, id)) {
            if (key(await source(manifest.project_files, id)) !== key(selected)) {
                throw new Error("Generation source reference was redirected");
            }
        }
        else if (!Array.isArray(bundle.resources) || !bundle.resources.some((item) => item.resource_id === id && item.source_file === true)) {
            throw new Error("Delivery source is not a declared project resource");
        }
    }
    if (Object.keys(manifest.project_files.refs).some(id => !Object.prototype.hasOwnProperty.call(bundle.project_files.refs, id))) {
        throw new Error("Generation source reference is missing");
    }
    return { bundle, manifest, sourcePaths, resolve: async (ref) => {
            if (!portable(ref)) {
                throw new Error("Unsafe delivery reference");
            }
            return ref.startsWith("sources/") ? source(bundle.project_files, ref.slice(8)) : secureProjectFile(root, path.resolve(root, ref));
        } };
}
function projectPathKey(file) { return key(file); }
