"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.MAX_CV_RESOURCE_BYTES = exports.CV_DELIVERY_ROLES = exports.CV_SOURCE_ROLES = exports.CV_INDEX_ROLE = void 0;
exports.validateFrozenCvDelivery = validateFrozenCvDelivery;
/** Required CV source inventory, independently checked before attaching a bundle. */
const crypto_1 = require("crypto");
const util_1 = require("util");
exports.CV_INDEX_ROLE = "cv_code_delivery_index";
exports.CV_SOURCE_ROLES = new Set(["cv_method_code", "cv_code_manifest", "cv_code_resource"]);
exports.CV_DELIVERY_ROLES = new Set([exports.CV_INDEX_ROLE, ...exports.CV_SOURCE_ROLES]);
exports.MAX_CV_RESOURCE_BYTES = 64 * 1024 * 1024;
function validateFrozenCvDelivery(canonicalBytes, generationResources, resources, indexBytes) {
    const fail = (detail) => { throw new Error(`Invalid CV delivery: ${detail}`); };
    const decode = (bytes) => JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    const canonical = decode(canonicalBytes);
    const selected = resources.filter(item => exports.CV_DELIVERY_ROLES.has(item.semantic_role));
    const frozen = generationResources.filter(item => exports.CV_DELIVERY_ROLES.has(item.semantic_role));
    const profile = canonical.cv_delivery;
    const mode = profile === undefined ? "parameters" : profile?.mode;
    if (mode === "parameters") {
        if (selected.length || frozen.length) {
            fail("parameter mode contains active code resources");
        }
        return;
    }
    if (mode !== "code") {
        fail("unsupported mode");
    }
    const byId = new Map(selected.map(item => [item.resource_id, item]));
    if (byId.size !== selected.length || selected.length !== frozen.length) {
        fail("source inventory size differs from frozen generation");
    }
    const indexes = frozen.filter(item => item.semantic_role === exports.CV_INDEX_ROLE);
    if (indexes.length !== 1 || !indexBytes) {
        fail("one complete code index is required");
    }
    for (const item of frozen) {
        const actual = byId.get(item.resource_id);
        const availability = item.semantic_role === exports.CV_INDEX_ROLE ? "startup" : "on_demand";
        if (!actual || item.kind !== "document" || item.necessity !== "required"
            || actual.necessity !== "required" || actual.availability !== availability
            || actual.semantic_role !== item.semantic_role || actual.media_type !== item.media_type
            || actual.sha256_bytes !== item.sha256_bytes || actual.size_bytes !== item.size_bytes) {
            fail("required resource is missing or differs from frozen descriptor");
        }
    }
    const descriptor = indexes[0];
    const exactIndex = indexBytes;
    if (descriptor.media_type !== "application/json" || descriptor.size_bytes !== exactIndex.length
        || descriptor.sha256_bytes !== `sha256:${(0, crypto_1.createHash)("sha256").update(exactIndex).digest("hex")}`) {
        fail("index bytes differ from descriptor");
    }
    const index = decode(exactIndex);
    if (index?.schema_version !== "screph.cv_code_delivery.v1" || index.json_role !== exports.CV_INDEX_ROLE
        || index.mode !== "code" || index.coverage !== "complete"
        || index.canonical_sha256 !== (0, crypto_1.createHash)("sha256").update(canonicalBytes).digest("hex")
        || !(0, util_1.isDeepStrictEqual)(index.profile, profile) || index.project_id !== canonical.project_info?.project_id
        || !Array.isArray(index.files) || !Array.isArray(index.subjects) || !Array.isArray(index.requirements)) {
        fail("index revision, profile or coverage is invalid");
    }
    const sources = frozen.filter(item => exports.CV_SOURCE_ROLES.has(item.semantic_role)
        && item.source_ref?.entity_kind === "cv_code_file");
    const byTarget = new Map(sources.map(item => [item.source_ref.entity_id, item]));
    const targets = new Set(index.files.map((item) => item?.target_ref));
    if (byTarget.size !== frozen.length - 1 || byTarget.size !== index.files.length
        || targets.size !== index.files.length) {
        fail("source target inventory is incomplete or ambiguous");
    }
    for (const declared of index.files) {
        const actual = byTarget.get(declared.target_ref);
        if (!actual || actual.sha256_bytes !== `sha256:${declared.sha256}`
            || actual.size_bytes !== declared.size_bytes || actual.media_type !== declared.media_type
            || actual.semantic_role !== declared.semantic_role) {
            fail("source bytes differ from index");
        }
    }
}
