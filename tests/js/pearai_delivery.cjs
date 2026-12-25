const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const syncFs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const entry = path.resolve(__dirname, '../../ide_interaction/pearai/screph_bridge_extension/out/extension.js');

async function workspace() {
  const root = await fs.mkdtemp(path.join(process.argv[2], 'pearai-'));
  await fs.mkdir(path.join(root, 'pearai_artifacts/requests'), {recursive: true});
  return root;
}
async function request(root, id, values = {}) {
  const file = path.join(root, 'pearai_artifacts/requests', `${id}.json`);
  await fs.writeFile(file, JSON.stringify({id, op: 'chat', source: 'screph', kind: 'project_context', message: id, ...values}));
  return file;
}
async function until(predicate) {
  const deadline = Date.now() + 4000;
  while (!await predicate()) {
    if (Date.now() > deadline) throw new Error('Bridge did not settle');
    await new Promise(resolve => setTimeout(resolve, 5));
  }
}
function loadBridge(root, execute) {
  const uri = {fsPath: root, toString: () => root};
  const folder = {uri};
  const state = {watchers: [], commands: new Map(), logs: [], folders: [folder], changed: null};
  const vscode = {
    Uri: {file: file => ({fsPath: file})},
    RelativePattern: class {constructor(base, pattern) {this.base = base; this.pattern = pattern;}},
    Disposable: class {constructor(dispose) {this.dispose = dispose;}},
    window: {createOutputChannel: () => ({appendLine: value => state.logs.push(value), dispose() {}})},
    commands: {
      executeCommand: execute,
      registerCommand: (name, fn) => {state.commands.set(name, fn); return {dispose() {}};},
    },
    workspace: {
      get workspaceFolders() {return state.folders;},
      getWorkspaceFolder: value => state.folders.find(item => !path.relative(item.uri.fsPath, value.fsPath).startsWith('..')),
      createFileSystemWatcher: () => {
        const watcher = {onDidCreate(fn) {this.created = fn;}, onDidChange(fn) {this.changed = fn;}, dispose() {this.disposed = true;}};
        state.watchers.push(watcher); return watcher;
      },
      onDidChangeWorkspaceFolders: fn => {state.changed = fn; return {dispose() {}};},
      findFiles: async pattern => {
        assert.equal(pattern.pattern, 'pearai_artifacts/requests/*.json');
        const dir = path.join(pattern.base.uri.fsPath, 'pearai_artifacts/requests');
        return (await fs.readdir(dir)).filter(name => name.endsWith('.json')).map(name => ({fsPath: path.join(dir, name)}));
      },
    },
  };
  const module = {exports: {}};
  vm.runInNewContext(syncFs.readFileSync(entry, 'utf8'), {
    module, exports: module.exports, require: name => name === 'vscode' ? vscode : require(name),
  }, {filename: entry});
  const context = {subscriptions: []};
  module.exports.activate(context);
  return {state, api: module.exports, scan: () => state.commands.get('screph.processRequests')()};
}

test('concurrent notifications dispatch once; receipt survives extension restart', async () => {
  const root = await workspace();
  const file = await request(root, 'one');
  let calls = 0, release;
  const gate = new Promise(resolve => {release = resolve;});
  const bridge = loadBridge(root, async () => {calls++; await gate;});
  bridge.state.watchers[0].created({fsPath: file});
  bridge.state.watchers[0].changed({fsPath: file});
  try {
    await until(() => calls === 1);
    assert.equal(calls, 1);
  } finally {release();}
  await bridge.scan();
  const marker = path.join(root, 'pearai_artifacts/responses/one.bridge.json');
  assert.equal(JSON.parse(await fs.readFile(marker, 'utf8')).status, 'sent_to_chat_open');
  bridge.api.deactivate();
  const reloaded = loadBridge(root, async () => {calls++;});
  await reloaded.scan();
  assert.equal(calls, 1);
  reloaded.api.deactivate();
});

test('distinct live requests are serialized and removed folders dispose their watcher', async () => {
  const root = await workspace();
  let calls = 0, release;
  const gate = new Promise(resolve => {release = resolve;});
  const bridge = loadBridge(root, async () => {calls++; if (calls === 1) await gate;});
  await bridge.scan();
  const first = await request(root, 'one');
  const second = await request(root, 'two');
  bridge.state.watchers[0].created({fsPath: first});
  bridge.state.watchers[0].created({fsPath: second});
  try {
    await until(() => calls === 1);
    await new Promise(resolve => setTimeout(resolve, 20));
    assert.equal(calls, 1);
  } finally {release();}
  await bridge.scan();
  assert.equal(calls, 2);
  const removed = bridge.state.folders;
  bridge.state.folders = [];
  bridge.state.changed({added: [], removed});
  assert.equal(bridge.state.watchers[0].disposed, true);
  bridge.api.deactivate();
});

test('invalid identity cannot write outside responses; uncertain receipt is not replayed', async () => {
  const root = await workspace();
  await request(root, 'bad', {id: '../../escaped'});
  const invalid = await request(root, 'invalid-utf8');
  const data = await fs.readFile(invalid);
  await fs.writeFile(invalid, Buffer.concat([data.subarray(0, data.length - 2), Buffer.from([255]), data.subarray(data.length - 2)]));
  await request(root, 'uncertain');
  const responses = path.join(root, 'pearai_artifacts/responses');
  await fs.mkdir(responses);
  await fs.writeFile(path.join(responses, 'uncertain.bridge.json'), JSON.stringify({status: 'processing'}));
  let calls = 0;
  const bridge = loadBridge(root, async () => {calls++;});
  await bridge.scan();
  assert.equal(calls, 0);
  assert.deepEqual(await fs.readdir(responses), ['uncertain.bridge.json']);
  assert.deepEqual(await fs.readdir(root), ['pearai_artifacts']);
  bridge.api.deactivate();
});
