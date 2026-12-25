const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = path.resolve(__dirname, '../../ide_interaction/codegen/editor_host/monaco_frontend/src/main.js');
let provider;
const monaco = {
  Range: class Range {
    constructor(startLineNumber, startColumn, endLineNumber, endColumn) {
      Object.assign(this, {startLineNumber, startColumn, endLineNumber, endColumn});
    }
  },
  languages: {
    CompletionItemKind: {Method: 0, Function: 1, Text: 18, Snippet: 28},
    CompletionItemInsertTextRule: {None: 0, InsertAsSnippet: 4},
    registerCompletionItemProvider(language, value) { provider = value; return {dispose() {}}; },
  },
};
const events = [];
const window = {setTimeout, clearTimeout, screphQtBridge: {postEvent(raw) {events.push(JSON.parse(raw));}}};
const context = vm.createContext({monaco, window, self: {}, console});
vm.runInContext(fs.readFileSync(source, 'utf8').replace(/^import .*;\r?\n/gm, ''), context);
const convert = vm.runInContext('lspCompletionItemToMonaco', context);
const model = {
  getWordUntilPosition() {return {startColumn: 1, endColumn: 8};},
  getLanguageId() {return 'python';}, getValue() {return 'func';},
  uri: {toString() {return 'file:///fixture.py';}},
};
const position = {lineNumber: 1, column: 5};
const replace = {start: {line: 0, character: 0}, end: {line: 0, character: 7}};
const insert = {start: {line: 0, character: 0}, end: {line: 0, character: 4}};
const item = convert({label: 'func', kind: 2, insertTextFormat: 2,
  textEdit: {newText: 'func(${1:value})$0', insert, replace}}, model, position);
assert.equal(item.kind, 0, 'Method must remain Method, whose Monaco enum value is zero');
assert.equal(item.insertTextRules, 4, 'Snippet placeholders must be interpreted');
assert.equal(item.range.insert.endColumn, 5);
assert.equal(item.range.replace.endColumn, 8, 'Insert and replace ranges have distinct semantics');
assert.equal(convert({label: 'delete', textEdit: {range: replace, newText: ''}}, model, position).insertText, '');
assert.equal(convert({label: 'empty', insertText: ''}, model, position).insertText, '');
assert.equal(convert({label: 'unknown', kind: 900}, model, position).kind, 18);

vm.runInContext('registerExternalLanguageFeatures("python", ["completion"])', context);
window.screphMonacoBridge.state.documents.set('fixture', {
  model, document: {documentId: 'fixture', uri: model.uri.toString(), version: 1}, dirty: false,
});
(async () => {
  for (let triggerKind = 0; triggerKind < 3; triggerKind++) {
    const promise = provider.provideCompletionItems(model, position, {
      triggerKind, triggerCharacter: triggerKind === 1 ? '.' : undefined,
    });
    const event = events.at(-1);
    assert.equal(event.type, 'languageServiceRequest');
    assert.equal(event.payload.params.context.triggerKind, triggerKind + 1);
    assert.equal(event.payload.params.context.triggerCharacter, triggerKind === 1 ? '.' : undefined);
    window.screphMonacoBridge.dispatchCommand({type: 'languageServiceResponse',
      requestId: event.payload.requestId, result: [{label: 'method', kind: 2}]});
    assert.equal((await promise).suggestions[0].kind, 0);
  }
  assert.equal(window.screphMonacoBridge.state.pendingLanguageServiceRequests.size, 0);
  console.log('Monaco completion conversion and request round trip passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
