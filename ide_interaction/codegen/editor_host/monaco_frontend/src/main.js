import * as monaco from "monaco-editor";
import editorWorker from "monaco-editor/esm/vs/editor/editor.worker?worker";
import jsonWorker from "monaco-editor/esm/vs/language/json/json.worker?worker";
import cssWorker from "monaco-editor/esm/vs/language/css/css.worker?worker";
import htmlWorker from "monaco-editor/esm/vs/language/html/html.worker?worker";
import tsWorker from "monaco-editor/esm/vs/language/typescript/ts.worker?worker";
import "./styles.css";

self.MonacoEnvironment = {
  getWorker(_workerId, label) {
    if (label === "json") {
      return new jsonWorker();
    }
    if (label === "css" || label === "scss" || label === "less") {
      return new cssWorker();
    }
    if (label === "html" || label === "handlebars" || label === "razor") {
      return new htmlWorker();
    }
    if (label === "typescript" || label === "javascript") {
      return new tsWorker();
    }
    return new editorWorker();
  },
};

const EDITOR_CONTRACT_VERSION = 7;
const DEFAULT_EDITOR_CONFIGURATION = Object.freeze({
  theme: "vs-dark",
  fontSize: 13,
  tabSize: 4,
  insertSpaces: true,
  wordWrap: "off",
  minimapEnabled: false,
  renderWhitespace: "selection",
  bracketPairColorization: true,
  readOnly: false,
});
const FRONTEND_LANGUAGE_WORKERS = Object.freeze([
  "javascript",
  "typescript",
  "json",
  "css",
  "scss",
  "less",
  "html",
  "handlebars",
  "razor",
]);

const state = {
  editor: null,
  navigationAction: null,
  navigationLabels: { showLinkedObjects: "" },
  navigationLinkListeners: new Set(),
  navigationCodeLensRegistration: null,
  documents: new Map(),
  checkpoints: new Map(),
  activeDocumentId: "",
  diffEditor: null,
  diffModels: null,
  diffPreview: null,
  configuration: { ...DEFAULT_EDITOR_CONFIGURATION },
  languageServices: [],
  languageServiceRegistrations: [],
  pendingLanguageServiceRequests: new Map(),
  nextLanguageServiceRequestId: 0,
};

function postEvent(event) {
  if (window.screphQtBridge && window.screphQtBridge.postEvent) {
    window.screphQtBridge.postEvent(JSON.stringify(event));
    return;
  }
  if (window.qtBridge && window.qtBridge.postEvent) {
    window.qtBridge.postEvent(JSON.stringify(event));
    return;
  }
  console.debug("[screph-monaco-event]", event);
}

function installQtBridge(onReady) {
  if (!window.qt || !window.qt.webChannelTransport || !window.QWebChannel) {
    return false;
  }
  new window.QWebChannel(window.qt.webChannelTransport, (channel) => {
    window.screphQtBridge = channel.objects.screphQtBridge;
    onReady();
  });
  return true;
}

function loadQtWebChannelScript(onLoaded) {
  if (!window.qt || !window.qt.webChannelTransport || window.QWebChannel) {
    return false;
  }
  const script = window.document.createElement("script");
  script.src = "qrc:///qtwebchannel/qwebchannel.js";
  script.dataset.screphQwebchannel = "true";
  script.onload = onLoaded;
  script.onerror = onLoaded;
  window.document.head.appendChild(script);
  return true;
}

function announceReady() {
  const ready = () =>
    postEvent({
      type: "ready",
      payload: {
        contractVersion: EDITOR_CONTRACT_VERSION,
        frontend: "monaco-editor",
        embeddedLanguageWorkers: [...FRONTEND_LANGUAGE_WORKERS],
      },
    });
  if (installQtBridge(ready)) {
    return;
  }
  if (
    loadQtWebChannelScript(() => {
      if (!installQtBridge(ready)) {
        ready();
      }
    })
  ) {
    return;
  }
  ready();
}

function editorOptions() {
  const configuration = state.configuration;
  return {
    theme: configuration.theme,
    readOnly: configuration.readOnly || [...state.checkpoints.values()].some((entry) => entry.has(state.activeDocumentId)),
    automaticLayout: true,
    glyphMargin: true,
    minimap: { enabled: configuration.minimapEnabled },
    scrollBeyondLastLine: false,
    fontSize: configuration.fontSize,
    wordWrap: configuration.wordWrap,
    renderWhitespace: configuration.renderWhitespace,
    bracketPairColorization: {
      enabled: configuration.bracketPairColorization,
    },
  };
}

function modelOptions() {
  return {
    tabSize: state.configuration.tabSize,
    insertSpaces: state.configuration.insertSpaces,
  };
}

function ensureCodeEditor() {
  if (state.editor) {
    return state.editor;
  }
  state.editor = monaco.editor.create(documentNode(), {
    ...editorOptions(),
    model: null,
  });
  state.editor.onDidChangeCursorSelection(() => {
    const record = activeDocumentRecord();
    const selection = state.editor && state.editor.getSelection();
    if (!record || !selection) {
      return;
    }
    postEvent({
      type: "selectionChanged",
      payload: {
        documentId: record.document.documentId,
        uri: record.document.uri,
        filePath: record.document.filePath || null,
        selectedText: record.model.getValueInRange(selection),
        start: record.model.getOffsetAt(selection.getStartPosition()),
        end: record.model.getOffsetAt(selection.getEndPosition()),
      },
    });
  });
  installNavigationAction(state.editor);
  state.editor.onMouseDown((event) => {
    if (event.target.type !== monaco.editor.MouseTargetType.GUTTER_GLYPH_MARGIN || !event.target.position) return;
    const record = activeDocumentRecord();
    if (!record) return;
    postEvent({ type: "debugBreakpointToggled", payload: {
      documentId: record.document.documentId, uri: record.document.uri,
      generation: record.document.generation, version: record.document.version,
      documentVersion: record.document.documentVersion, line: event.target.position.lineNumber,
    }});
  });
  installNavigationCodeLenses();
  return state.editor;
}

function installNavigationAction(editor) {
  if (state.navigationAction) {
    state.navigationAction.dispose();
    state.navigationAction = null;
  }
  if (!state.navigationLabels.showLinkedObjects) {
    return;
  }
  state.navigationAction = editor.addAction({
    id: "screph.showLinkedObjects",
    label: state.navigationLabels.showLinkedObjects,
    contextMenuGroupId: "navigation",
    contextMenuOrder: 2,
    run: (editor, argumentsValue) => {
      const record = activeDocumentRecord();
      if (argumentsValue && argumentsValue.inline === true) {
        const inlineLink = navigationLinkForArguments(record, argumentsValue);
        if (inlineLink) {
          postDomainNavigation(record, inlineLink.line, inlineLink.column, true);
        }
        return;
      }
      const position = editor && editor.getPosition();
      if (!record || !position) {
        return;
      }
      postDomainNavigation(record, position.lineNumber, position.column);
    },
  });
}

function postDomainNavigation(record, line, column, inline = false) {
  if (!record || !Number.isInteger(line) || !Number.isInteger(column)) {
    return;
  }
  postEvent({
    type: "domainNavigationRequested",
    payload: {
      documentId: record.document.documentId,
      uri: record.document.uri,
      generation: record.document.generation,
      version: record.document.version,
      documentVersion: record.document.documentVersion,
      line,
      column,
      ...(inline ? { inline: true } : {}),
    },
  });
}

function installNavigationCodeLenses() {
  if (state.navigationCodeLensRegistration) {
    return;
  }
  state.navigationCodeLensRegistration = monaco.languages.registerCodeLensProvider("*", {
    onDidChange: (listener) => {
      state.navigationLinkListeners.add(listener);
      return { dispose: () => state.navigationLinkListeners.delete(listener) };
    },
    provideCodeLenses(model) {
      const record = Array.from(state.documents.values()).find(
        (item) => item.model === model,
      );
      if (!record || record.model.isDisposed()) {
        return { lenses: [], dispose() {} };
      }
      const action = state.editor && state.editor.getAction("screph.showLinkedObjects");
      if (!action) {
        return { lenses: [], dispose() {} };
      }
      return {
        lenses: record.navigationLinks.map((link) => ({
          range: new monaco.Range(link.line, link.column, link.line, link.column),
          command: {
            id: action.id,
            title: link.title,
            tooltip: link.tooltip,
            arguments: [{
              inline: true,
              documentId: record.document.documentId,
              uri: record.document.uri,
              generation: record.document.generation,
              version: record.document.version,
              documentVersion: record.document.documentVersion,
              line: link.line,
              column: link.column,
            }],
          },
        })),
        dispose() {},
      };
    },
  });
}

function navigationLinkForArguments(record, value) {
  if (!record || !value || value.inline !== true || value.documentId !== record.document.documentId
      || value.uri !== record.document.uri || value.generation !== record.document.generation
      || value.version !== record.document.version || value.documentVersion !== record.document.documentVersion
      || !Number.isInteger(value.line) || !Number.isInteger(value.column)) {
    return null;
  }
  return record.navigationLinks.find(
    (link) => link.line === value.line && link.column === value.column,
  ) || null;
}

function notifyNavigationLinksChanged() {
  for (const listener of [...state.navigationLinkListeners]) {
    listener(undefined);
  }
}

function clearNavigationLinks(record) {
  if (!record || !record.navigationLinks.length) {
    return;
  }
  record.navigationLinks = [];
  notifyNavigationLinksChanged();
}

function ensureDocumentRecord(document) {
  const documentId = String(
    document.documentId || document.uri || "screph-codegen://documents/active",
  );
  const language = normalizeLanguage(document.language);
  const uri = monaco.Uri.parse(
    document.uri || `screph-codegen://documents/${encodeURIComponent(documentId)}`,
  );
  let record = state.documents.get(documentId);

  if (record && record.model.uri.toString() !== uri.toString()) {
    disposeDocumentRecord(record);
    state.documents.delete(documentId);
    record = null;
  }

  if (!record) {
    const model = monaco.editor.createModel(document.text || "", language, uri);
    model.updateOptions(modelOptions());
    record = {
      document: {
        ...document,
        documentId,
        uri: uri.toString(),
        language,
        generation: document.generation ?? document.version ?? 0,
        documentVersion: document.documentVersion ?? 0,
      },
      model,
      dirty: Boolean(document.dirty),
      suppressChanges: false,
      decorationIds: [],
      revealDecorationIds: [],
      revealTimer: null,
      navigationLinks: [],
      contentSubscription: null,
    };
    record.contentSubscription = model.onDidChangeContent(() => {
      if (record.suppressChanges) {
        return;
      }
      clearNavigationLinks(record);
      record.dirty = true;
      record.document.documentVersion = Number(record.document.documentVersion || 0) + 1;
      postEvent({ type: "documentChanged", payload: snapshotPayload(record) });
    });
    state.documents.set(documentId, record);
    return record;
  }

  const nextGeneration = document.generation ?? document.version ?? record.document.generation ?? 0;
  const nextDocumentVersion = document.documentVersion ?? record.document.documentVersion ?? 0;
  const replacesPublication = record.document.uri !== uri.toString()
    || record.document.generation !== nextGeneration
    || record.document.documentVersion !== nextDocumentVersion;
  const nextText = String(document.text || "");
  if (replacesPublication || record.model.getValue() !== nextText) {
    clearNavigationLinks(record);
  }
  record.document = {
    ...record.document,
    ...document,
    documentId,
    uri: uri.toString(),
    language,
    generation: nextGeneration,
    documentVersion: nextDocumentVersion,
  };
  record.dirty = Boolean(document.dirty);
  if (record.model.getValue() !== nextText) {
    record.suppressChanges = true;
    try {
      record.model.setValue(nextText);
    } finally {
      record.suppressChanges = false;
    }
  }
  if (record.model.getLanguageId() !== language) {
    monaco.editor.setModelLanguage(record.model, language);
  }
  record.model.updateOptions(modelOptions());
  return record;
}

function showDocument(document) {
  disposeDiffSurface();
  const record = ensureDocumentRecord(document);
  state.activeDocumentId = record.document.documentId;
  ensureCodeEditor().setModel(record.model);
  state.editor.updateOptions(editorOptions());
  return record;
}

function activateDocument(document) {
  disposeDiffSurface();
  const record = state.documents.get(document.documentId) || ensureDocumentRecord(document);
  state.activeDocumentId = record.document.documentId;
  ensureCodeEditor().setModel(record.model);
  state.editor.updateOptions(editorOptions());
  return record;
}

function closeDocument(command) {
  const documentId = String(command.documentId || "");
  const record = state.documents.get(documentId);
  if (record) {
    if (state.editor && state.editor.getModel() === record.model) {
      state.editor.setModel(null);
    }
    disposeDocumentRecord(record);
    state.documents.delete(documentId);
  }
  if (state.activeDocumentId === documentId) {
    state.activeDocumentId = "";
  }
  if (command.nextDocument) {
    const nextRecord = activateDocument(command.nextDocument);
    postEvent({ type: "snapshot", payload: snapshotPayload(nextRecord) });
  }
}

function revealRange(command) {
  const request = command && command.request;
  if (!request || typeof request !== "object") {
    return false;
  }
  const acknowledge = (success, error = "") => {
    postEvent({
      type: "rangeRevealed",
      payload: {
        requestId: request.requestId,
        documentId: request.documentId,
        uri: request.uri,
        generation: request.generation,
        version: request.version,
        startLine: request.startLine,
        startColumn: request.startColumn,
        endLine: request.endLine,
        endColumn: request.endColumn,
        success,
        error,
      },
    });
  };
  const record = state.documents.get(String(request.documentId || ""));
  if (!record || record.model.isDisposed()) {
    acknowledge(false, "The requested document is closed.");
    return true;
  }
  if (
    record.model.uri.toString() !== monaco.Uri.parse(String(request.uri || "")).toString()
    || record.document.generation !== request.generation
    || record.document.documentVersion !== request.version
  ) {
    acknowledge(false, "The requested document publication changed.");
    return true;
  }
  const range = checkedMonacoRange(record.model, request);
  if (!range) {
    acknowledge(false, "The requested range is outside the current document.");
    return true;
  }
  activateDocument(record.document);
  const editor = ensureCodeEditor();
  editor.setSelection(range);
  editor.revealRangeInCenterIfOutsideViewport(range);
  if (request.focus !== false) {
    editor.focus();
  }
  highlightRevealedRange(record, range);
  acknowledge(true);
  return true;
}

function checkedMonacoRange(model, request) {
  const values = [
    request.startLine,
    request.startColumn,
    request.endLine,
    request.endColumn,
  ];
  if (!values.every((value) => Number.isInteger(value) && value >= 1)) {
    return null;
  }
  if (request.startLine > model.getLineCount() || request.endLine > model.getLineCount()) {
    return null;
  }
  if (
    request.startColumn > model.getLineMaxColumn(request.startLine)
    || request.endColumn > model.getLineMaxColumn(request.endLine)
    || request.endLine < request.startLine
    || (request.endLine === request.startLine && request.endColumn < request.startColumn)
  ) {
    return null;
  }
  return new monaco.Range(
    request.startLine,
    request.startColumn,
    request.endLine,
    request.endColumn,
  );
}

function highlightRevealedRange(record, range) {
  if (record.revealTimer) {
    window.clearTimeout(record.revealTimer);
  }
  record.revealDecorationIds = record.model.deltaDecorations(
    record.revealDecorationIds,
    [{ range, options: { inlineClassName: "screph-codegen-revealed-range" } }],
  );
  record.revealTimer = window.setTimeout(() => {
    if (!record.model.isDisposed()) {
      record.revealDecorationIds = record.model.deltaDecorations(
        record.revealDecorationIds,
        [],
      );
    }
    record.revealTimer = null;
  }, 1800);
}

function reconcileDocuments(command) {
  const activeId = state.activeDocumentId;
  const selection = state.editor ? state.editor.getSelection() : null;
  // Read every model before disposing any URI. Text typed while Python was
  // completing the disk operation must survive a rename or become a draft.
  const transfers = command.documents.map((entry) => {
    const previous = state.documents.get(entry.previousDocumentId);
    return {
      previousDocumentId: entry.previousDocumentId,
      document: previous
        ? { ...entry.document, text: previous.model.getValue(),
            dirty: Boolean(entry.document.dirty || previous.dirty) }
        : entry.document,
    };
  });
  disposeDiffSurface();
  for (const entry of transfers) {
    closeDocument({ documentId: entry.previousDocumentId });
  }
  for (const entry of transfers) {
    const record = ensureDocumentRecord(entry.document);
    postEvent({ type: "snapshot", payload: snapshotPayload(record) });
  }
  state.activeDocumentId = command.activeDocumentId;
  const active = activeDocumentRecord();
  if (active) {
    const editor = ensureCodeEditor();
    editor.setModel(active.model);
    const activeTransfer = transfers.find((entry) => entry.previousDocumentId === activeId);
    if (selection && (!activeTransfer || activeTransfer.document.documentId === state.activeDocumentId)) {
      editor.setSelection(selection);
    }
  }
}

function disposeDocumentRecord(record) {
  if (record.contentSubscription) {
    record.contentSubscription.dispose();
  }
  clearNavigationLinks(record);
  if (record.decorationIds.length) {
    record.model.deltaDecorations(record.decorationIds, []);
  }
  if (record.revealTimer) {
    window.clearTimeout(record.revealTimer);
  }
  if (record.revealDecorationIds.length) {
    record.model.deltaDecorations(record.revealDecorationIds, []);
  }
  record.model.dispose();
}

function releaseCheckpoint(requestId) {
  state.checkpoints.delete(requestId);
  if (state.editor) state.editor.updateOptions(editorOptions());
}

function captureSelection(command) {
  const request = command.request || {};
  const record = activeDocumentRecord();
  const fail = () => postEvent({ type: "selectionCaptured", payload: {
    requestId: request.requestId, success: false,
  } });
  if (!record || !state.editor || state.diffPreview
      || record.model !== state.editor.getModel() || record.model.isDisposed()
      || record.document.documentId !== request.documentId
      || record.model.uri.toString() !== monaco.Uri.parse(request.uri).toString()
      || record.document.generation !== request.generation
      || record.document.version !== request.version
      || record.document.documentVersion !== request.documentVersion
      || request.maxBytes !== 8192) {
    fail(); return;
  }
  const selection = state.editor.getSelection();
  if (!selection || selection.isEmpty()) { fail(); return; }
  if (record.model.getOffsetAt(selection.getStartPosition()) !== request.selectionStart
      || record.model.getOffsetAt(selection.getEndPosition()) !== request.selectionEnd) {
    fail(); return;
  }
  const excerpt = record.model.getValueInRange(selection);
  if (new TextEncoder().encode(excerpt).length > request.maxBytes) { fail(); return; }
  postEvent({ type: "selectionCaptured", payload: {
    requestId: request.requestId, success: true,
    documentId: record.document.documentId, uri: request.uri,
    generation: record.document.generation, version: record.document.version,
    documentVersion: record.document.documentVersion,
    range: { start_line: selection.startLineNumber, start_column: selection.startColumn,
      end_line: selection.endLineNumber, end_column: selection.endColumn }, excerpt,
  } });
}

function checkpointDocuments(command) {
  const records = new Map();
  for (const binding of command.documents) {
    const record = state.documents.get(binding.documentId);
    if (!record || record.document.version !== binding.version
        || record.model.uri.toString() !== monaco.Uri.parse(binding.uri).toString()
        || [...state.checkpoints.values()].some((entry) => entry.has(binding.documentId))) {
      postEvent({ type: "documentsCheckpointed", payload: {requestId: command.requestId,
        success: false, error: "The document publication changed before its snapshot."} });
      return;
    }
    records.set(binding.documentId, {record, modelVersion: record.model.getVersionId(), publication: record.document.version});
  }
  state.checkpoints.set(command.requestId, records);
  if (state.editor) state.editor.updateOptions(editorOptions());
  postEvent({ type: "documentsCheckpointed", payload: {requestId: command.requestId,
    success: true, documents: [...records.values()].map((entry) => snapshotPayload(entry.record))} });
}

function finishCheckpoint(command) {
  const checkpoint = state.checkpoints.get(command.requestId);
  if (!checkpoint) {
    postEvent({type: "checkpointFinished", payload: {requestId: command.requestId,
      success: false, error: "The document checkpoint is no longer active."} });
    return;
  }
  const changed = command.actions.some((action) => {
    const entry = checkpoint.get(action.previousDocumentId);
    return !entry || entry.record !== state.documents.get(action.previousDocumentId)
      || entry.publication !== entry.record.document.version
      || (action.action === "edit" && state.configuration.readOnly)
      || ((action.action === "close" || action.action === "reload" || action.action === "edit" || action.close)
          && entry.modelVersion !== entry.record.model.getVersionId());
  });
  // A save already committed on disk still gets its new baseline even if a
  // later edit prevents closing. Never replace that later edit with saved text.
  for (const action of command.actions) {
    const entry = checkpoint.get(action.previousDocumentId);
    if (!entry || entry.record !== state.documents.get(action.previousDocumentId)) continue;
    let record = entry.record;
    if (action.action === "edit" && !changed) {
      // One undoable edit on the existing model. Its content event is the
      // acknowledgement consumed by the Python document owner.
      record.model.pushStackElement();
      record.model.pushEditOperations([], [{ range: record.model.getFullModelRange(), text: action.text }], () => null);
      // Monaco inserts using the model's current EOL (CRLF for an empty
      // Windows document). Preserve the requested bytes in this same undo
      // group before acknowledging the owner's exact-text replacement.
      // Apply EOL after text: changing an empty model's EOL alone emits a
      // content event without a text change and would skew document versions.
      const eol = action.text.match(/\r\n|\n/)?.[0];
      if (eol) record.model.pushEOL(eol === "\r\n"
        ? monaco.editor.EndOfLineSequence.CRLF : monaco.editor.EndOfLineSequence.LF);
      record.model.pushStackElement();
      postEvent({type: "snapshot", payload: snapshotPayload(record)});
    }
    if (action.action === "saved" || action.action === "reload") {
      const text = action.action === "reload" && !changed ? action.document.text : record.model.getValue();
      const dirty = action.action === "saved" ? text !== action.savedText : (changed || action.document.dirty);
      if (action.document.documentId !== action.previousDocumentId || monaco.Uri.parse(action.document.uri).toString() !== record.model.uri.toString()) {
        const wasActive = state.activeDocumentId === action.previousDocumentId;
        closeDocument({documentId: action.previousDocumentId});
        record = ensureDocumentRecord({...action.document, text, dirty});
        if (wasActive) state.activeDocumentId = record.document.documentId;
      } else {
        record = ensureDocumentRecord({...action.document, text, dirty});
      }
      checkpoint.set(record.document.documentId, {record});
      postEvent({type: "snapshot", payload: snapshotPayload(record)});
    }
    if (changed) {
      postEvent({type: "snapshot", payload: snapshotPayload(record)});
    }
  }
  // Keep models and their read-only lease until Python accepts this reply.
  // A lost acknowledgement must never destroy a document or its undo history.
  // Python then dispatches closeDocument (if requested) followed by release.
  if (!state.documents.has(state.activeDocumentId)) {
    state.activeDocumentId = [...state.documents.keys()].at(-1) || "";
  }
  ensureCodeEditor().setModel(activeDocumentRecord()?.model || null);
  state.editor.updateOptions(editorOptions());
  postEvent({type: "checkpointFinished", payload: {requestId: command.requestId,
    success: !changed, error: changed ? "New editor changes prevented closing or reloading the document." : ""} });
}

function showDiff(preview) {
  disposeDiffSurface();
  if (state.editor) {
    state.editor.dispose();
    state.editor = null;
  }
  state.navigationAction = null;
  const language = normalizeLanguage(preview.language);
  const originalModel = monaco.editor.createModel(
    preview.originalText || "",
    language,
    monaco.Uri.parse(preview.originalUri),
  );
  const modifiedModel = monaco.editor.createModel(
    preview.modifiedText || "",
    language,
    monaco.Uri.parse(preview.modifiedUri),
  );
  originalModel.updateOptions(modelOptions());
  modifiedModel.updateOptions(modelOptions());
  state.diffEditor = monaco.editor.createDiffEditor(documentNode(), {
    ...editorOptions(),
    readOnly: true,
    originalEditable: false,
    renderSideBySide: true,
  });
  state.diffModels = { original: originalModel, modified: modifiedModel };
  state.diffPreview = { ...preview };
  state.diffEditor.setModel({ original: originalModel, modified: modifiedModel });
  postEvent({
    type: "diffOpened",
    payload: { previewId: preview.previewId || "", title: preview.title || "" },
  });
}

function disposeDiffSurface() {
  if (state.diffEditor) {
    state.diffEditor.dispose();
    state.diffEditor = null;
  }
  if (state.diffModels) {
    state.diffModels.original.dispose();
    state.diffModels.modified.dispose();
    state.diffModels = null;
  }
  state.diffPreview = null;
}

function closeDiff(command) {
  const previewId = state.diffPreview && state.diffPreview.previewId;
  disposeDiffSurface();
  if (command.document) {
    activateDocument(command.document);
  } else {
    ensureCodeEditor().setModel(null);
  }
  postEvent({ type: "diffClosed", payload: { previewId: previewId || "" } });
}

function configureEditor(command) {
  if (command.contractVersion !== EDITOR_CONTRACT_VERSION) {
    throw new Error(
      `Unsupported editor contract version: ${command.contractVersion}`,
    );
  }
  const configuration = validateEditorConfiguration(command.configuration);
  const languageServices = validateLanguageServices(command.languageServices);
  state.configuration = configuration;
  state.languageServices = languageServices;
  installExternalLanguageServices(languageServices);

  monaco.editor.setTheme(configuration.theme);
  if (state.editor) {
    state.editor.updateOptions(editorOptions());
  }
  if (state.diffEditor) {
    state.diffEditor.updateOptions({
      ...editorOptions(),
      readOnly: true,
      originalEditable: false,
      renderSideBySide: true,
    });
  }
  for (const record of state.documents.values()) {
    record.model.updateOptions(modelOptions());
  }
  if (state.diffModels) {
    state.diffModels.original.updateOptions(modelOptions());
    state.diffModels.modified.updateOptions(modelOptions());
  }

  postEvent({
    type: "configurationApplied",
    payload: {
      contractVersion: EDITOR_CONTRACT_VERSION,
      configuration: { ...configuration },
      languageServices: languageServices.map((item) => ({ ...item })),
    },
  });
}

function configureNavigation(command) {
  const labels = command && command.labels;
  const showLinkedObjects = labels && labels.showLinkedObjects;
  if (typeof showLinkedObjects !== "string" || !showLinkedObjects.trim()) {
    throw new Error("Monaco navigation labels must include showLinkedObjects.");
  }
  state.navigationLabels = { showLinkedObjects };
  if (state.editor) {
    installNavigationAction(state.editor);
  }
}

function setNavigationLinks(command) {
  const document = command && command.document;
  const record = document && state.documents.get(String(document.documentId || ""));
  if (!record || !documentMatchesRecord(document, record) || !Array.isArray(command.links)
      || command.links.length > 2000) {
    return false;
  }
  const links = [];
  const lines = new Set();
  for (const value of command.links) {
    if (!value || !Number.isInteger(value.line) || !Number.isInteger(value.column)
        || value.line < 1 || value.column < 1 || value.line > record.model.getLineCount()
        || value.column > record.model.getLineMaxColumn(value.line) || lines.has(value.line)
        || typeof value.title !== "string" || !value.title.trim() || value.title.length > 512
        || typeof value.tooltip !== "string" || !value.tooltip.trim() || value.tooltip.length > 2048) {
      return false;
    }
    lines.add(value.line);
    links.push({ line: value.line, column: value.column, title: value.title, tooltip: value.tooltip });
  }
  record.navigationLinks = links;
  notifyNavigationLinksChanged();
  return true;
}

function documentMatchesRecord(document, record) {
  try {
    return document.documentId === record.document.documentId
      && monaco.Uri.parse(String(document.uri || "")).toString() === record.model.uri.toString()
      && document.generation === record.document.generation
      && document.version === record.document.version
      && document.documentVersion === record.document.documentVersion;
  } catch (_error) {
    return false;
  }
}

function installExternalLanguageServices(languageServices) {
  while (state.languageServiceRegistrations.length) {
    state.languageServiceRegistrations.pop().dispose();
  }
  for (const capability of languageServices) {
    if (capability.mode !== "external_lsp") {
      continue;
    }
    for (const language of capability.languages) {
      registerExternalLanguageFeatures(language, capability.features || []);
    }
  }
}

function registerExternalLanguageFeatures(language, features) {
  const featureSet = new Set(features);
  if (featureSet.has("completion")) {
    state.languageServiceRegistrations.push(
      monaco.languages.registerCompletionItemProvider(language, {
        triggerCharacters: [".", "(", "[", "\"", "'"],
        provideCompletionItems: async (model, position, context) => {
          const result = await requestLanguageService(
            "textDocument/completion",
            model,
            {
              textDocument: { uri: model.uri.toString() },
              position: toLspPosition(position),
              context: {
                // Monaco numbers completion triggers from zero; LSP from one.
                triggerKind: context.triggerKind + 1,
                triggerCharacter: context.triggerCharacter,
              },
            },
          );
          const rawItems = Array.isArray(result)
            ? result
            : Array.isArray(result && result.items)
              ? result.items
              : [];
          return {
            incomplete: Boolean(result && result.isIncomplete),
            suggestions: rawItems.map((item) =>
              lspCompletionItemToMonaco(item, model, position),
            ),
          };
        },
      }),
    );
  }
  if (featureSet.has("hover")) {
    state.languageServiceRegistrations.push(
      monaco.languages.registerHoverProvider(language, {
        provideHover: async (model, position) => {
          const result = await requestLanguageService("textDocument/hover", model, {
            textDocument: { uri: model.uri.toString() },
            position: toLspPosition(position),
          });
          if (!result) {
            return null;
          }
          return {
            contents: lspMarkupToMonaco(result.contents),
            range: result.range ? lspRangeToMonaco(result.range) : undefined,
          };
        },
      }),
    );
  }
  if (featureSet.has("definitions")) {
    state.languageServiceRegistrations.push(
      monaco.languages.registerDefinitionProvider(language, {
        provideDefinition: async (model, position) => {
          const result = await requestLanguageService(
            "textDocument/definition",
            model,
            {
              textDocument: { uri: model.uri.toString() },
              position: toLspPosition(position),
            },
          );
          if (!result) {
            return null;
          }
          const locations = Array.isArray(result) ? result : [result];
          return locations
            .map(lspLocationToMonaco)
            .filter((location) => Boolean(location));
        },
      }),
    );
  }
  if (featureSet.has("formatting")) {
    state.languageServiceRegistrations.push(
      monaco.languages.registerDocumentFormattingEditProvider(language, {
        provideDocumentFormattingEdits: async (model, options) => {
          const result = await requestLanguageService(
            "textDocument/formatting",
            model,
            {
              textDocument: { uri: model.uri.toString() },
              options: {
                tabSize: options.tabSize,
                insertSpaces: options.insertSpaces,
                trimTrailingWhitespace: true,
                insertFinalNewline: true,
                trimFinalNewlines: true,
              },
            },
          );
          return Array.isArray(result)
            ? result.map(lspTextEditToMonaco).filter((edit) => Boolean(edit))
            : [];
        },
      }),
    );
  }
  if (featureSet.has("signature_help")) {
    state.languageServiceRegistrations.push(
      monaco.languages.registerSignatureHelpProvider(language, {
        signatureHelpTriggerCharacters: ["(", ","],
        provideSignatureHelp: async (model, position, _token, context) => {
          const result = await requestLanguageService(
            "textDocument/signatureHelp",
            model,
            {
              textDocument: { uri: model.uri.toString() },
              position: toLspPosition(position),
              context: {
                triggerKind: context.triggerKind,
                triggerCharacter: context.triggerCharacter || null,
                isRetrigger: Boolean(context.isRetrigger),
              },
            },
          );
          if (!result) {
            return null;
          }
          return {
            value: {
              signatures: (result.signatures || []).map((signature) => ({
                label: String(signature.label || ""),
                documentation: lspDocumentationToMonaco(signature.documentation),
                parameters: (signature.parameters || []).map((parameter) => ({
                  label: parameter.label,
                  documentation: lspDocumentationToMonaco(parameter.documentation),
                })),
              })),
              activeSignature: result.activeSignature || 0,
              activeParameter: result.activeParameter || 0,
            },
            dispose() {},
          };
        },
      }),
    );
  }
}

function requestLanguageService(method, model, params) {
  const language = model.getLanguageId();
  const requestId = `lsp-${Date.now()}-${++state.nextLanguageServiceRequestId}`;
  const record = Array.from(state.documents.values()).find(
    (item) => item.model === model,
  );
  if (!record) {
    return Promise.reject(new Error("The Monaco model is not a Screph document."));
  }
  return new Promise((resolve, reject) => {
    const timeoutId = window.setTimeout(() => {
      state.pendingLanguageServiceRequests.delete(requestId);
      reject(new Error(`Language service request timed out: ${method}`));
    }, 15000);
    state.pendingLanguageServiceRequests.set(requestId, {
      resolve,
      reject,
      timeoutId,
    });
    postEvent({
      type: "languageServiceRequest",
      payload: {
        requestId,
        method,
        uri: model.uri.toString(),
        language,
        params,
        document: snapshotPayload(record),
      },
    });
  });
}

function resolveLanguageServiceRequest(command) {
  const requestId = String(command.requestId || "");
  const pending = state.pendingLanguageServiceRequests.get(requestId);
  if (!pending) {
    return;
  }
  state.pendingLanguageServiceRequests.delete(requestId);
  window.clearTimeout(pending.timeoutId);
  if (command.error) {
    const message =
      typeof command.error === "string"
        ? command.error
        : String(command.error.message || "Language server request failed.");
    pending.reject(new Error(message));
    return;
  }
  pending.resolve(command.result === undefined ? null : command.result);
}

function toLspPosition(position) {
  return {
    line: Math.max(0, position.lineNumber - 1),
    character: Math.max(0, position.column - 1),
  };
}

function lspPositionToMonaco(position) {
  return {
    lineNumber: Math.max(1, Number(position && position.line) + 1 || 1),
    column: Math.max(1, Number(position && position.character) + 1 || 1),
  };
}

function lspRangeToMonaco(range) {
  const start = lspPositionToMonaco(range && range.start);
  const end = lspPositionToMonaco(range && range.end);
  return new monaco.Range(
    start.lineNumber,
    start.column,
    end.lineNumber,
    end.column,
  );
}

function lspCompletionItemToMonaco(item, model, position) {
  const word = model.getWordUntilPosition(position);
  const defaultRange = new monaco.Range(
    position.lineNumber,
    word.startColumn,
    position.lineNumber,
    word.endColumn,
  );
  const textEdit = item.textEdit || null;
  const editRange = textEdit?.range
    ? lspRangeToMonaco(textEdit.range)
    : textEdit?.insert && textEdit?.replace
      ? { insert: lspRangeToMonaco(textEdit.insert), replace: lspRangeToMonaco(textEdit.replace) }
      : defaultRange;
  return {
    label: item.label,
    kind: lspCompletionKind(item.kind),
    detail: item.detail || "",
    documentation: lspDocumentationToMonaco(item.documentation),
    insertText:
      textEdit?.newText ?? item.insertText ?? String(item.label || ""),
    insertTextRules: item.insertTextFormat === 2
      ? monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet
      : monaco.languages.CompletionItemInsertTextRule.None,
    range: editRange,
    sortText: item.sortText,
    filterText: item.filterText,
    preselect: Boolean(item.preselect),
    additionalTextEdits: Array.isArray(item.additionalTextEdits)
      ? item.additionalTextEdits
          .map(lspTextEditToMonaco)
          .filter((edit) => Boolean(edit))
      : undefined,
  };
}

function lspCompletionKind(value) {
  const kinds = {
    1: monaco.languages.CompletionItemKind.Text,
    2: monaco.languages.CompletionItemKind.Method,
    3: monaco.languages.CompletionItemKind.Function,
    4: monaco.languages.CompletionItemKind.Constructor,
    5: monaco.languages.CompletionItemKind.Field,
    6: monaco.languages.CompletionItemKind.Variable,
    7: monaco.languages.CompletionItemKind.Class,
    8: monaco.languages.CompletionItemKind.Interface,
    9: monaco.languages.CompletionItemKind.Module,
    10: monaco.languages.CompletionItemKind.Property,
    11: monaco.languages.CompletionItemKind.Unit,
    12: monaco.languages.CompletionItemKind.Value,
    13: monaco.languages.CompletionItemKind.Enum,
    14: monaco.languages.CompletionItemKind.Keyword,
    15: monaco.languages.CompletionItemKind.Snippet,
    16: monaco.languages.CompletionItemKind.Color,
    17: monaco.languages.CompletionItemKind.File,
    18: monaco.languages.CompletionItemKind.Reference,
    19: monaco.languages.CompletionItemKind.Folder,
    20: monaco.languages.CompletionItemKind.EnumMember,
    21: monaco.languages.CompletionItemKind.Constant,
    22: monaco.languages.CompletionItemKind.Struct,
    23: monaco.languages.CompletionItemKind.Event,
    24: monaco.languages.CompletionItemKind.Operator,
    25: monaco.languages.CompletionItemKind.TypeParameter,
  };
  return kinds[Number(value)] ?? monaco.languages.CompletionItemKind.Text;
}

function lspTextEditToMonaco(edit) {
  if (!edit || !edit.range) {
    return null;
  }
  return {
    range: lspRangeToMonaco(edit.range),
    text: String(edit.newText || ""),
  };
}

function lspLocationToMonaco(location) {
  if (!location) {
    return null;
  }
  const uri = location.uri || location.targetUri;
  const range = location.range || location.targetSelectionRange || location.targetRange;
  if (!uri || !range) {
    return null;
  }
  return { uri: monaco.Uri.parse(uri), range: lspRangeToMonaco(range) };
}

function lspDocumentationToMonaco(value) {
  if (!value) {
    return undefined;
  }
  if (typeof value === "string") {
    return { value };
  }
  if (typeof value === "object" && typeof value.value === "string") {
    return { value: value.value };
  }
  return { value: String(value) };
}

function lspMarkupToMonaco(contents) {
  const values = Array.isArray(contents) ? contents : [contents];
  return values
    .filter((value) => value !== null && value !== undefined)
    .map((value) => {
      if (typeof value === "string") {
        return { value };
      }
      if (value.language && typeof value.value === "string") {
        return { value: `\`\`\`${value.language}\n${value.value}\n\`\`\`` };
      }
      return { value: String(value.value || "") };
    });
}

function validateEditorConfiguration(rawConfiguration) {
  if (!rawConfiguration || typeof rawConfiguration !== "object") {
    throw new Error("Missing Monaco editor configuration.");
  }
  const configuration = { ...rawConfiguration };
  requireChoice(configuration.theme, ["vs", "vs-dark", "hc-black", "hc-light"], "theme");
  requireIntegerRange(configuration.fontSize, 10, 32, "fontSize");
  requireIntegerRange(configuration.tabSize, 1, 8, "tabSize");
  requireBoolean(configuration.insertSpaces, "insertSpaces");
  requireChoice(
    configuration.wordWrap,
    ["off", "on", "wordWrapColumn", "bounded"],
    "wordWrap",
  );
  requireBoolean(configuration.minimapEnabled, "minimapEnabled");
  requireChoice(
    configuration.renderWhitespace,
    ["none", "boundary", "selection", "trailing", "all"],
    "renderWhitespace",
  );
  requireBoolean(
    configuration.bracketPairColorization,
    "bracketPairColorization",
  );
  requireBoolean(configuration.readOnly, "readOnly");
  return configuration;
}

function validateLanguageServices(rawServices) {
  if (!Array.isArray(rawServices)) {
    throw new Error("Missing Monaco language-service capability catalog.");
  }
  return rawServices.map((rawCapability) => {
    if (!rawCapability || typeof rawCapability !== "object") {
      throw new Error("Invalid Monaco language-service capability.");
    }
    const capability = { ...rawCapability };
    if (!String(capability.capabilityId || "").trim()) {
      throw new Error("Language-service capabilityId is required.");
    }
    if (!Array.isArray(capability.languages) || !capability.languages.length) {
      throw new Error("Language-service languages are required.");
    }
    if (!Array.isArray(capability.features)) {
      throw new Error("Language-service features must be an array.");
    }
    return capability;
  });
}

function requireChoice(value, choices, name) {
  if (!choices.includes(value)) {
    throw new Error(`Unsupported Monaco ${name}: ${value}`);
  }
}

function requireIntegerRange(value, minimum, maximum, name) {
  if (!Number.isInteger(value) || value < minimum || value > maximum) {
    throw new Error(
      `Monaco ${name} must be an integer in [${minimum}, ${maximum}].`,
    );
  }
}

function requireBoolean(value, name) {
  if (typeof value !== "boolean") {
    throw new Error(`Monaco ${name} must be a boolean.`);
  }
}

function dispatchCommand(command) {
  const type = command && command.type;
  if (type === "configureNavigation") {
    configureNavigation(command);
    return true;
  }
  if (type === "setNavigationLinks") {
    return setNavigationLinks(command);
  }
  if (type === "configureEditor") {
    try {
      configureEditor(command);
    } catch (error) {
      postEvent({
        type: "configurationRejected",
        payload: {
          contractVersion: EDITOR_CONTRACT_VERSION,
          message: String(error && error.message ? error.message : error),
        },
      });
    }
    return true;
  }
  if (type === "openDocument") {
    const record = showDocument(command.document || {});
    postEvent({ type: "snapshot", payload: snapshotPayload(record) });
    return true;
  }
  if (type === "activateDocument") {
    const record = activateDocument(command.document);
    postEvent({ type: "snapshot", payload: snapshotPayload(record) });
    return true;
  }
  if (type === "revealRange") {
    return revealRange(command);
  }
  if (type === "captureSelection") { captureSelection(command); return true; }
  if (type === "checkpointDocuments") { checkpointDocuments(command); return true; }
  if (type === "finishCheckpoint") { finishCheckpoint(command); return true; }
  if (type === "releaseCheckpoint") { releaseCheckpoint(command.requestId); return true; }
  if (type === "closeDocument") {
    closeDocument(command);
    return true;
  }
  if (type === "reconcileDocuments") {
    reconcileDocuments(command);
    return true;
  }
  if (type === "requestSnapshot") {
    const record = activeDocumentRecord();
    if (record) {
      postEvent({ type: "snapshot", payload: snapshotPayload(record) });
    }
    return true;
  }
  if (type === "setDiagnostics") {
    applyDiagnostics(command);
    return true;
  }
  if (type === "languageServiceResponse") {
    resolveLanguageServiceRequest(command);
    return true;
  }
  if (type === "setDecorations") {
    applyDecorations(command);
    return true;
  }
  if (type === "showDiff") {
    showDiff(command.preview || {});
    return true;
  }
  if (type === "closeDiff") {
    closeDiff(command);
    return true;
  }
  return false;
}

function activeDocumentRecord() {
  return state.documents.get(state.activeDocumentId) || null;
}

function snapshotPayload(record = activeDocumentRecord()) {
  if (!record) {
    return {
      documentId: "",
      uri: "",
      filePath: null,
      language: "plaintext",
      text: "",
      dirty: false,
      clean: true,
      version: 0,
    };
  }
  const document = record.document;
  return {
    documentId: document.documentId || "",
    uri: document.uri || "",
    filePath: document.filePath || null,
    language: document.language || "plaintext",
    text: record.model.getValue(),
    dirty: record.dirty,
    clean: !record.dirty,
    generation: document.generation || 0,
    version: document.version || 0,
    documentVersion: document.documentVersion || 0,
  };
}

function modelForUri(uri) {
  const target = String(uri || "");
  for (const record of state.documents.values()) {
    if (record.model.uri.toString() === target) {
      return record.model;
    }
  }
  if (state.diffModels) {
    if (state.diffModels.original.uri.toString() === target) {
      return state.diffModels.original;
    }
    if (state.diffModels.modified.uri.toString() === target) {
      return state.diffModels.modified;
    }
  }
  return null;
}

function applyDiagnostics(command) {
  const model = modelForUri(command.uri);
  if (!model) {
    return;
  }
  const markers = (command.diagnostics || []).map((item) => ({
    severity: normalizeMarkerSeverity(item.severity),
    message: String(item.message || ""),
    startLineNumber: positiveInteger(item.startLineNumber, 1),
    startColumn: positiveInteger(item.startColumn, 1),
    endLineNumber: positiveInteger(item.endLineNumber, item.startLineNumber || 1),
    endColumn: positiveInteger(item.endColumn, item.startColumn || 1),
    source: item.source || "screph",
    code: item.code,
  }));
  monaco.editor.setModelMarkers(
    model,
    String(command.owner || "screph-codegen"),
    markers,
  );
}

function applyDecorations(command) {
  const targetUri = monaco.Uri.parse(String(command.uri || "")).toString();
  const record = Array.from(state.documents.values()).find(
    (item) => item.model.uri.toString() === targetUri,
  );
  if (!record) {
    return;
  }
  const decorations = (command.decorations || []).map((item) => ({
    range: new monaco.Range(...item.range),
    options: item.options || {},
  }));
  record.decorationIds = record.model.deltaDecorations(
    record.decorationIds,
    decorations,
  );
}

function normalizeMarkerSeverity(value) {
  if (typeof value === "number") {
    return value;
  }
  const severity = String(value || "error").toLowerCase();
  if (severity === "warning" || severity === "warn") {
    return monaco.MarkerSeverity.Warning;
  }
  if (severity === "info" || severity === "information") {
    return monaco.MarkerSeverity.Info;
  }
  if (severity === "hint") {
    return monaco.MarkerSeverity.Hint;
  }
  return monaco.MarkerSeverity.Error;
}

function positiveInteger(value, fallback) {
  const number = Number.parseInt(value, 10);
  return Number.isFinite(number) && number > 0 ? number : fallback;
}

function normalizeLanguage(language) {
  return language || "plaintext";
}

function documentNode() {
  const node = window.document.getElementById("editor");
  if (!node) {
    throw new Error("Missing #editor node.");
  }
  return node;
}

window.screphMonacoBridge = {
  dispatchCommand,
  postEvent,
  state,
};

announceReady();
