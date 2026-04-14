import * as vscode from "vscode";
import { promises as fs } from "fs";
import * as path from "path";

const processed = new Set<string>();
const LOG_CHANNEL = "Screph Codex Bridge";
const output = vscode.window.createOutputChannel(LOG_CHANNEL);
let commandsLogged = false;

function stringifyError(error: unknown): string {
  if (error instanceof Error) {
    return `${error.name}: ${error.message}`;
  }
  try {
    return JSON.stringify(error);
  } catch {
    return String(error);
  }
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function pathExists(targetPath: string): Promise<boolean> {
  try {
    await fs.access(targetPath);
    return true;
  } catch {
    return false;
  }
}

async function writeBridgeEvent(
  requestPath: string,
  requestId: string,
  status: string,
  details: string,
): Promise<void> {
  try {
    const requestsDir = path.dirname(requestPath);
    const artifactsDir = path.dirname(requestsDir);
    const responsesDir = path.join(artifactsDir, "responses");
    await fs.mkdir(responsesDir, { recursive: true });
    const safeId = requestId.trim() || path.basename(requestPath, ".json");
    const markerPath = path.join(responsesDir, `${safeId}.bridge.json`);
    const payload = {
      id: safeId,
      status,
      details,
      request_path: requestPath,
      timestamp: new Date().toISOString(),
    };
    await fs.writeFile(markerPath, JSON.stringify(payload, null, 2), "utf-8");
  } catch {}
}

async function logCommandAvailability(): Promise<void> {
  if (commandsLogged) {
    return;
  }
  commandsLogged = true;
  try {
    const commands = await vscode.commands.getCommands(true);
    const required = [
      "chatgpt.openSidebar",
      "chatgpt.newChat",
      "chatgpt.addFileToThread",
      "chatgpt.addFilesToThread",
      "workbench.action.chat.open",
    ];
    const available = required
      .map((command) => `${command}=${commands.includes(command) ? "yes" : "no"}`)
      .join(", ");
    output.appendLine(`Команды Codex: ${available}`);
  } catch (error) {
    output.appendLine(
      `Не удалось получить список команд: ${stringifyError(error)}`,
    );
  }
}

function normalizeKind(rawKind: unknown): string {
  return String(rawKind || "").trim();
}

function normalizeAttachments(payload: any): string[] {
  const values: unknown[] = [];
  if (Array.isArray(payload?.attachments)) {
    values.push(...payload.attachments);
  }
  values.push(payload?.guide_path, payload?.project_json);
  const result: string[] = [];
  const seen = new Set<string>();
  for (const value of values) {
    const normalized = String(value || "").trim();
    if (!normalized || seen.has(normalized)) {
      continue;
    }
    seen.add(normalized);
    result.push(normalized);
  }
  return result;
}

async function attachFileToThread(filePath: string): Promise<boolean> {
  if (!(await pathExists(filePath))) {
    output.appendLine(`Файл не найден, пропуск attach: ${filePath}`);
    return false;
  }
  try {
    const document = await vscode.workspace.openTextDocument(vscode.Uri.file(filePath));
    await vscode.window.showTextDocument(document, {
      preview: false,
      preserveFocus: true,
    });
    try {
      await vscode.commands.executeCommand("chatgpt.addFilesToThread", [document.uri]);
      output.appendLine(`Файл прикреплен через addFilesToThread: ${filePath}`);
      return true;
    } catch (errorBulk) {
      output.appendLine(
        `addFilesToThread не сработал для ${filePath}: ${stringifyError(errorBulk)}`,
      );
    }
    try {
      await vscode.commands.executeCommand("chatgpt.addFileToThread", document.uri);
      output.appendLine(`Файл прикреплен через addFileToThread(uri): ${filePath}`);
      return true;
    } catch (errorUri) {
      output.appendLine(
        `addFileToThread(uri) не сработал для ${filePath}: ${stringifyError(errorUri)}`,
      );
    }
    await vscode.commands.executeCommand("chatgpt.addFileToThread");
    output.appendLine(`Файл прикреплен через active editor: ${filePath}`);
    return true;
  } catch (error) {
    output.appendLine(`Не удалось прикрепить файл ${filePath}: ${stringifyError(error)}`);
    return false;
  }
}

async function submitToCodex(
  message: string,
  attachments: string[],
): Promise<{ sent: boolean; attachedCount: number; fallback: string }> {
  if (!message.trim()) {
    return { sent: false, attachedCount: 0, fallback: "empty_message" };
  }
  await logCommandAvailability();
  let attachedCount = 0;
  try {
    output.appendLine("Открытие sidebar Codex");
    await vscode.commands.executeCommand("chatgpt.openSidebar");
    await delay(250);
  } catch (error) {
    output.appendLine(`chatgpt.openSidebar не сработал: ${stringifyError(error)}`);
  }
  try {
    output.appendLine("Создание нового треда Codex");
    await vscode.commands.executeCommand("chatgpt.newChat");
    await delay(250);
  } catch (error) {
    output.appendLine(`chatgpt.newChat не сработал: ${stringifyError(error)}`);
  }
  for (const attachment of attachments) {
    if (await attachFileToThread(attachment)) {
      attachedCount += 1;
      await delay(100);
    }
  }
  try {
    output.appendLine("Отправка сообщения через workbench.action.chat.open");
    await vscode.commands.executeCommand("workbench.action.chat.open", {
      query: message,
      isPartialQuery: false,
    });
    output.appendLine("Сообщение отправлено в чат Codex");
    return { sent: true, attachedCount, fallback: "" };
  } catch (errorOpen) {
    output.appendLine(`Ошибка chat.open: ${stringifyError(errorOpen)}`);
  }
  try {
    await vscode.env.clipboard.writeText(message);
    await vscode.window.showInformationMessage(
      "Screph подготовил prompt для Codex. Сообщение скопировано в буфер обмена.",
    );
    output.appendLine("Prompt скопирован в буфер обмена как fallback");
    return {
      sent: false,
      attachedCount,
      fallback: "clipboard_manual_paste_required",
    };
  } catch (errorClipboard) {
    output.appendLine(
      `Не удалось записать prompt в clipboard: ${stringifyError(errorClipboard)}`,
    );
    return { sent: false, attachedCount, fallback: "chat_open_failed" };
  }
}

async function parseRequest(filePath: string): Promise<any | null> {
  let raw = "";
  try {
    raw = await fs.readFile(filePath, "utf-8");
  } catch (error) {
    output.appendLine(`Не удалось прочитать файл ${filePath}: ${stringifyError(error)}`);
    return null;
  }
  try {
    return JSON.parse(raw);
  } catch (error) {
    const preview = raw.slice(0, 180).replace(/\s+/g, " ");
    output.appendLine(
      `Некорректный JSON ${filePath}: ${stringifyError(error)}; preview="${preview}"`,
    );
    return null;
  }
}

async function handleRequest(filePath: string): Promise<void> {
  if (processed.has(filePath)) {
    return;
  }
  const data = await parseRequest(filePath);
  if (!data) {
    return;
  }
  const kind = normalizeKind(data?.kind);
  if (kind && kind !== "generate_code" && kind !== "project_context") {
    output.appendLine(`Пропуск kind=${kind}: ${filePath}`);
    return;
  }
  const requestId = String(data?.id || "").trim();
  const message = String(data?.message || "").trim();
  const attachments = normalizeAttachments(data);
  if (!message) {
    await writeBridgeEvent(
      filePath,
      requestId,
      "rejected_empty_message",
      "message is empty",
    );
    return;
  }
  output.appendLine(
    `Обработка запроса: id=${requestId || "unknown"} kind=${kind || "unknown"} attachments=${attachments.length}`,
  );
  await writeBridgeEvent(
    filePath,
    requestId,
    "processing",
    "request accepted by Codex bridge",
  );
  const result = await submitToCodex(message, attachments);
  processed.add(filePath);
  if (result.sent) {
    await writeBridgeEvent(
      filePath,
      requestId,
      "sent_to_codex_chat",
      `message submitted; attached=${result.attachedCount}`,
    );
    return;
  }
  await writeBridgeEvent(
    filePath,
    requestId,
    result.fallback || "codex_chat_failed",
    `message not auto-submitted; attached=${result.attachedCount}`,
  );
}

function createWatcher(
  folder: vscode.WorkspaceFolder,
  subscriptions: vscode.Disposable[],
): void {
  const pattern = new vscode.RelativePattern(folder, "codex_artifacts/requests/*.json");
  const watcher = vscode.workspace.createFileSystemWatcher(pattern);
  const onEvent = (uri: vscode.Uri) => {
    void handleRequest(uri.fsPath);
  };
  watcher.onDidCreate(onEvent, null, subscriptions);
  watcher.onDidChange(onEvent, null, subscriptions);
  subscriptions.push(watcher);
}

async function scanExistingRequests(): Promise<void> {
  const files = await vscode.workspace.findFiles("**/codex_artifacts/requests/*.json");
  for (const file of files) {
    await handleRequest(file.fsPath);
  }
}

export function activate(context: vscode.ExtensionContext): void {
  output.show(true);
  output.appendLine("Screph Codex Bridge activate()");
  const folders = vscode.workspace.workspaceFolders || [];
  for (const folder of folders) {
    createWatcher(folder, context.subscriptions);
  }
  context.subscriptions.push(
    vscode.workspace.onDidChangeWorkspaceFolders((event) => {
      for (const folder of event.added) {
        createWatcher(folder, context.subscriptions);
      }
    }),
  );
  context.subscriptions.push(
    vscode.commands.registerCommand("screph.codex.processRequests", async () => {
      await scanExistingRequests();
    }),
  );
  void scanExistingRequests();
}

export function deactivate(): void {}
