"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.activate = activate;
exports.deactivate = deactivate;
const vscode = require("vscode");
const fs_1 = require("fs");
const path = require("path");
const crypto_1 = require("crypto");
const util_1 = require("util");
const pending = new Set();
const watchers = new Map();
const output = vscode.window.createOutputChannel("Screph Bridge");
let queue = Promise.resolve();
let active = false;
function stringifyError(error) {
    return error instanceof Error ? `${error.name}: ${error.message}` : String(error);
}
async function requestMarker(filePath) {
    const folder = vscode.workspace.getWorkspaceFolder(vscode.Uri.file(filePath));
    if (!folder)
        throw new Error("Request is not in an open workspace");
    const root = await fs_1.promises.realpath(folder.uri.fsPath);
    const request = await fs_1.promises.realpath(filePath);
    const requestsDir = path.join(root, "pearai_artifacts", "requests");
    if (path.relative(requestsDir, path.dirname(request)) !== "" || path.extname(request) !== ".json") {
        throw new Error("Request must be in the workspace's pearai_artifacts/requests directory");
    }
    const responsesDir = path.join(root, "pearai_artifacts", "responses");
    await fs_1.promises.mkdir(responsesDir, { recursive: true });
    if (path.relative(responsesDir, await fs_1.promises.realpath(responsesDir)) !== "") {
        throw new Error("Response directory must not redirect outside its declared location");
    }
    return path.join(responsesDir, `${path.basename(request, ".json")}.bridge.json`);
}
async function publishMarker(markerPath, payload) {
    const temporary = `${markerPath}.${(0, crypto_1.randomUUID)()}.tmp`;
    const stream = await fs_1.promises.open(temporary, "wx");
    try {
        try {
            await stream.writeFile(JSON.stringify(payload, null, 2), "utf-8");
            await stream.sync();
        }
        finally {
            await stream.close();
        }
        await fs_1.promises.rename(temporary, markerPath);
    }
    finally {
        await fs_1.promises.rm(temporary, { force: true });
    }
}
async function handleRequest(filePath) {
    if (!active)
        return;
    const markerPath = await requestMarker(filePath);
    const bytes = await fs_1.promises.readFile(filePath);
    let data;
    try {
        data = JSON.parse(new util_1.TextDecoder("utf-8", { fatal: true }).decode(bytes));
    }
    catch {
        throw new Error("Request contains invalid UTF-8 or JSON");
    }
    const requestId = path.basename(filePath, ".json");
    if (!data || Array.isArray(data) || data.id !== requestId || data.op !== "chat" || data.source !== "screph") {
        throw new Error("Invalid Screph request identity or operation");
    }
    if (data.kind !== "generate_code" && data.kind !== "project_context") {
        throw new Error(`Unsupported Screph request kind: ${String(data.kind)}`);
    }
    if (typeof data.message !== "string" || !data.message.trim()) {
        throw new Error("Screph request message is empty");
    }
    const base = { id: requestId, request_path: filePath, timestamp: new Date().toISOString() };
    let claim;
    try {
        claim = await fs_1.promises.open(markerPath, "wx");
    }
    catch (error) {
        if (error.code === "EEXIST") {
            output.appendLine(`Skipping a request with an existing receipt: ${requestId}`);
            return;
        }
        throw error;
    }
    try {
        await claim.writeFile(JSON.stringify({ ...base, status: "processing", details: "request claimed by bridge" }), "utf-8");
        await claim.sync();
    }
    catch (error) {
        await claim.close();
        await fs_1.promises.rm(markerPath, { force: true });
        throw error;
    }
    await claim.close();
    let status;
    let details;
    try {
        if (!active || !vscode.workspace.getWorkspaceFolder(vscode.Uri.file(filePath))) {
            status = "cancelled";
            details = "Extension or workspace closed before delivery";
        }
        else {
            await vscode.commands.executeCommand("workbench.action.chat.open", {
                query: data.message.trim(), isPartialQuery: false,
            });
            status = "sent_to_chat_open";
            details = "executeCommand(workbench.action.chat.open) completed";
        }
    }
    catch (error) {
        status = "chat_open_failed";
        details = stringifyError(error);
    }
    // If publishing the outcome fails, keep the processing receipt. Replaying an
    // operation whose external result is unknown could send the prompt twice.
    await publishMarker(markerPath, { ...base, status, details, timestamp: new Date().toISOString() });
    if (active)
        output.appendLine(`${requestId}: ${status}`);
}
function queueRequest(filePath) {
    const key = path.resolve(filePath);
    if (pending.has(key))
        return queue;
    pending.add(key);
    queue = queue.then(() => handleRequest(key)).catch(error => {
        if (active)
            output.appendLine(`Request error ${key}: ${stringifyError(error)}`);
    }).finally(() => pending.delete(key));
    return queue;
}
function createWatcher(folder) {
    const key = folder.uri.toString();
    if (watchers.has(key))
        return;
    const watcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(folder, "pearai_artifacts/requests/*.json"));
    const onEvent = (uri) => { void queueRequest(uri.fsPath); };
    watcher.onDidCreate(onEvent);
    watcher.onDidChange(onEvent);
    watchers.set(key, watcher);
}
async function scanExistingRequests() {
    for (const folder of vscode.workspace.workspaceFolders || []) {
        const files = await vscode.workspace.findFiles(new vscode.RelativePattern(folder, "pearai_artifacts/requests/*.json"));
        files.sort((left, right) => left.fsPath.localeCompare(right.fsPath));
        for (const file of files)
            await queueRequest(file.fsPath);
    }
}
function activate(context) {
    active = true;
    context.subscriptions.push(output);
    for (const folder of vscode.workspace.workspaceFolders || [])
        createWatcher(folder);
    context.subscriptions.push(new vscode.Disposable(() => {
        for (const watcher of watchers.values())
            watcher.dispose();
        watchers.clear();
    }), vscode.workspace.onDidChangeWorkspaceFolders(event => {
        for (const folder of event.removed) {
            const key = folder.uri.toString();
            watchers.get(key)?.dispose();
            watchers.delete(key);
        }
        for (const folder of event.added)
            createWatcher(folder);
        void scanExistingRequests().catch(error => { if (active)
            output.appendLine(stringifyError(error)); });
    }), vscode.commands.registerCommand("screph.processRequests", scanExistingRequests));
    // Automatic processing is the existing Screph -> PearAI launch contract.
    // The former consent function always forced acceptance and had unreachable UI.
    void scanExistingRequests().catch(error => { if (active)
        output.appendLine(stringifyError(error)); });
}
function deactivate() {
    active = false;
    for (const watcher of watchers.values())
        watcher.dispose();
    watchers.clear();
}
