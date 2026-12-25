const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const syncFs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createRequire} = require('node:module');
const test = require('node:test');
const entry = path.resolve(__dirname, '../../ide_interaction/codex_vscode/codex_vscode_bridge_extension/out/extension.js');

function bridge(roots = [], overrides = {}) {
  const state = {folders: roots.map(root => ({uri: {fsPath: root}})), watchers: [], logs: [], commands: new Map()};
  const disposable = () => ({dispose() {}});
  const vscode = {
    Disposable: class {constructor(fn) {this.dispose = fn;}},
    RelativePattern: class {constructor(base, pattern) {this.base = base; this.pattern = pattern;}},
    StatusBarAlignment: {Left: 1},
    window: {
      createOutputChannel: () => ({appendLine: line => state.logs.push(line), show() {}, dispose() {}}),
      createStatusBarItem: () => ({show() {}, hide() {}, dispose() {}}),
      showErrorMessage: line => state.logs.push(line), showWarningMessage: line => state.logs.push(line),
    },
    commands: {registerCommand: (name, fn) => {state.commands.set(name, fn); return disposable();}},
    workspace: {
      get workspaceFolders() {return state.folders;},
      getConfiguration: () => ({get: (name, defaultValue) => defaultValue}),
      onDidChangeWorkspaceFolders: fn => {state.changed = fn; return disposable();},
      createFileSystemWatcher: () => {
        const watcher = {onDidCreate(fn) {this.created = fn;}, onDidChange(fn) {this.changed = fn;}, dispose() {this.disposed = true;}};
        state.watchers.push(watcher); return watcher;
      },
    },
  };
  const module = {exports: {}};
  const requireBuilt = createRequire(entry);
  const source = syncFs.readFileSync(entry, 'utf8') + '\nmodule.exports.testApi = {parseRequest, writeFileAtomic, validateRequestWorkspaceAndAttachments, validateAttachmentManifestBeforeComposer};';
  vm.runInNewContext(source, {
    module, exports: module.exports, Buffer, process, URL, setTimeout, clearTimeout, setInterval, clearInterval,
    Date: class extends Date {static now() {return 1800000000000;}},
    require: name => name === 'vscode' ? vscode : name === 'fs' && overrides.fs ? overrides.fs : requireBuilt(name),
  }, {filename: entry});
  const context = {subscriptions: []};
  return {state, api: module.exports.testApi, activate: () => module.exports.activate(context),
    close() {for (const item of context.subscriptions) item.dispose(); module.exports.deactivate();}};
}
async function workspace() {
  const root = await fs.mkdtemp(path.join(process.argv[2], 'codex-'));
  await fs.mkdir(path.join(root, 'codex_artifacts/requests'), {recursive: true});
  return root;
}
async function until(predicate) {
  const deadline = Date.now() + 4000;
  while (!await predicate()) {
    if (Date.now() > deadline) throw new Error('Bridge did not settle');
    await new Promise(resolve => setTimeout(resolve, 5));
  }
}

test('malformed UTF-8 and JSON are rejected without logging request contents', async () => {
  const root = await workspace();
  const {api, state} = bridge([root]);
  for (const [id, content] of [['invalid_utf8', Buffer.from([123, 34, 120, 34, 58, 34, 255, 34, 125])],
    ['invalid_json', Buffer.from('{"private-note":"PRIVATE_FIXTURE_TEXT"')]]) {
    const file = path.join(root, 'codex_artifacts/requests', `${id}.json`);
    await fs.writeFile(file, content);
    assert.equal(await api.parseRequest(file), null);
    const receipt = JSON.parse(await fs.readFile(path.join(root, 'codex_artifacts/responses', `${id}.bridge.json`), 'utf8'));
    assert.equal(receipt.status, 'failed_invalid_json');
    assert.ok(!receipt.details.includes('PRIVATE_FIXTURE_TEXT'));
  }
  assert.ok(!state.logs.join('\n').includes('PRIVATE_FIXTURE_TEXT'));
});

test('same-clock writes use independent temporary files; failed publication preserves the old receipt', async () => {
  const root = await workspace();
  const file = path.join(root, 'receipt.json');
  const {api} = bridge();
  await Promise.all(Array.from({length: 16}, (_, index) => api.writeFileAtomic(file, JSON.stringify({index, text: 'x'.repeat(4096)}))));
  const previous = await fs.readFile(file, 'utf8');
  assert.equal(JSON.parse(previous).text.length, 4096);
  assert.equal(JSON.parse(previous).index, 15, 'Publications to one file preserve invocation order');
  const failing = bridge([], {fs: {...syncFs, promises: {...fs, rename: async () => {throw new Error('rename unavailable');}}}});
  await assert.rejects(failing.api.writeFileAtomic(file, 'new value'), /rename unavailable/);
  assert.equal(await fs.readFile(file, 'utf8'), previous);
  assert.deepEqual((await fs.readdir(root)).sort(), ['codex_artifacts', 'receipt.json']);
});

test('generic requests and attachment revalidation reject a closed workspace', async () => {
  const root = await workspace();
  const file = path.join(root, 'codex_artifacts/requests', 'request.json');
  await fs.writeFile(file, '{}');
  const {api, state} = bridge([root]);
  await api.validateRequestWorkspaceAndAttachments(file, root, []);
  state.folders = [];
  await assert.rejects(api.validateRequestWorkspaceAndAttachments(file, root, []), error => error.status === 'failed_workspace_mismatch');
  await assert.rejects(api.validateAttachmentManifestBeforeComposer(root, []), error => error.status === 'failed_workspace_mismatch');
});

test('adding a workspace scans existing requests; removing it releases its watcher', async () => {
  const root = await workspace();
  const file = path.join(root, 'codex_artifacts/requests', 'bad.json');
  await fs.writeFile(file, '{');
  const runtime = bridge();
  runtime.activate();
  try {
    const folder = {uri: {fsPath: root}};
    runtime.state.folders = [folder];
    runtime.state.changed({added: [folder], removed: []});
    await until(async () => {try {await fs.stat(path.join(root, 'codex_artifacts/responses/bad.bridge.json')); return true;} catch {return false;}});
    assert.equal(runtime.state.watchers.length, 1);
    runtime.state.folders = [];
    runtime.state.changed({added: [], removed: [folder]});
    assert.equal(runtime.state.watchers[0].disposed, true);
  } finally {runtime.close();}
});
