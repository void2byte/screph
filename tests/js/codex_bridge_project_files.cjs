const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const syncFs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createRequire} = require('node:module');
const {createHash} = require('node:crypto');
const entry = path.resolve(__dirname, '../../ide_interaction/codex_vscode/codex_vscode_bridge_extension/out/extension.js');
const requestPath = process.argv[2];
const request = JSON.parse(syncFs.readFileSync(requestPath, 'utf8'));
const vscode = {
  window: {createOutputChannel: () => ({appendLine() {}})},
  workspace: {workspaceFolders: [{uri: {fsPath: request.workspace}}]},
};
const moduleTarget = {exports: {}};
const requireBuilt = createRequire(entry);
vm.runInNewContext(syncFs.readFileSync(entry, 'utf8') + '\nmodule.exports.testApi = {normalizeAgentHandoffV2, normalizeAttachmentManifest, validateRequestWorkspaceAndAttachments, validateAttachmentManifestBeforeComposer, verifyAgentHandoffV2AttachmentImmediatelyBeforeUse};', {
  module: moduleTarget, exports: moduleTarget.exports, Buffer, process, URL, Error,
  setTimeout, clearTimeout, setInterval, clearInterval,
  require: name => name === 'vscode' ? vscode : requireBuilt(name),
}, {filename: entry});
const api = moduleTarget.exports.testApi;
const digest = bytes => 'sha256:' + createHash('sha256').update(bytes).digest('hex');
const bundlePath = request.agent_handoff_v2.bundle_path;
const originalBundleBytes = syncFs.readFileSync(bundlePath);
const originalBundle = JSON.parse(originalBundleBytes);
function handoff() {
  const entries = api.normalizeAttachmentManifest(request, request.attachments);
  return api.normalizeAgentHandoffV2(request, request.id, request.workspace, request.attachments, entries, requestPath);
}
async function writeBundle(bundle) {
  const bytes = Buffer.from(JSON.stringify(bundle));
  await fs.writeFile(bundlePath, bytes);
  request.agent_handoff_v2.bundle_sha256_bytes = digest(bytes);
  const attachment = request.attachment_manifest.find(item => item.path === bundlePath);
  attachment.sha256 = digest(bytes).slice(7); attachment.size_bytes = bytes.length;
}
(async () => {
  const largeAttachments = Array.from({length: 3}, (_, index) => ({
    path: path.join(request.workspace, `large-${index}.bin`), sha256: '0'.repeat(64), size_bytes: 32 * 1024 * 1024,
  }));
  assert.equal(api.normalizeAttachmentManifest({attachment_manifest: largeAttachments}, largeAttachments.map(item => item.path)).length, 3);
  const selected = handoff();
  await moduleTarget.exports.validateAgentHandoffV2Bundle(selected);
  await api.validateRequestWorkspaceAndAttachments(requestPath, request.workspace, request.attachments, selected);
  await api.validateAttachmentManifestBeforeComposer(request.workspace, request.attachment_manifest, selected);
  for (const attachment of request.attachments) {
    await api.verifyAgentHandoffV2AttachmentImmediatelyBeforeUse(attachment, selected);
  }
  // A signed transport cannot redirect a generation-issued reference.
  const ids = Object.keys(originalBundle.project_files.refs);
  if (ids.length) {
    const redirected = structuredClone(originalBundle);
    redirected.project_files.refs[ids[0]].ref = '../outside.json';
    await writeBundle(redirected);
    await assert.rejects(moduleTarget.exports.validateAgentHandoffV2Bundle(handoff()), /source reference|Unsafe|Invalid/);
  }
  // An arbitrary alias not issued by the owner is rejected before reading it.
  const undeclared = structuredClone(originalBundle);
  undeclared.documents.canonical_ref = 'sources/unissued';
  await writeBundle(undeclared);
  await assert.rejects(moduleTarget.exports.validateAgentHandoffV2Bundle(handoff()), /not issued|document refs/);
  // Changing actual source bytes after the captured revision requires a fresh handoff.
  await writeBundle(originalBundle);
  const canonicalRef = originalBundle.documents.canonical_ref;
  const loaded = await requireBuilt('./projectFiles').loadProjectFiles(handoff());
  const canonical = await loaded.resolve(canonicalRef);
  const bytes = await fs.readFile(canonical);
  await fs.writeFile(canonical, Buffer.concat([bytes, Buffer.from(' ')]));
  await assert.rejects(moduleTarget.exports.validateAgentHandoffV2Bundle(handoff()), /changed|digest/);
  await fs.writeFile(canonical, bytes);
  await moduleTarget.exports.validateAgentHandoffV2Bundle(handoff());
  console.log('selected project policy and source authority verified');
})().catch(error => {console.error(error); process.exitCode = 1;});
