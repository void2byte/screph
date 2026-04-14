import * as vscode from "vscode";
import { promises as fs } from "fs";
import * as path from "path";

const processed = new Set<string>();
const CONSENT_KEY = "screphBridgeConsent";
const LOG_CHANNEL = "Screph Bridge";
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

async function logChatCommandAvailability(): Promise<void> {
  if (commandsLogged) {
    return;
  }
  commandsLogged = true;
  try {
    const commands = await vscode.commands.getCommands(true);
    const required = ["workbench.action.chat.open"];
    const available = required
      .map((command) => `${command}=${commands.includes(command) ? "yes" : "no"}`)
      .join(", ");
    output.appendLine(`Команды чата: ${available}`);
  } catch (error) {
    output.appendLine(`Не удалось получить список команд: ${stringifyError(error)}`);
  }
}

async function sendViaChatOpen(message: string): Promise<void> {
  await vscode.commands.executeCommand("workbench.action.chat.open", {
    query: message,
    isPartialQuery: false,
  });
}

async function submitToChat(message: string): Promise<boolean> {
  if (!message.trim()) {
    return false;
  }
  await logChatCommandAvailability();
  try {
    output.appendLine("Отправка через workbench.action.chat.open");
    await sendViaChatOpen(message);
    output.appendLine("Сообщение отправлено через chat.open");
    return true;
  } catch (errorOpen) {
    output.appendLine(`Ошибка chat.open: ${stringifyError(errorOpen)}`);
    return false;
  }
}

function normalizeKind(rawKind: unknown): string {
  return String(rawKind || "").trim();
}

async function parseRequest(filePath: string): Promise<any | null> {
  let raw = "";
  try {
    raw = await fs.readFile(filePath, "utf-8");
  } catch (error) {
    output.appendLine(
      `Не удалось прочитать файл: ${filePath}; error=${stringifyError(error)}`,
    );
    return null;
  }
  try {
    return JSON.parse(raw);
  } catch (error) {
    const preview = raw.slice(0, 180).replace(/\s+/g, " ");
    output.appendLine(
      `Некорректный JSON: ${filePath}; error=${stringifyError(error)}; preview="${preview}"`,
    );
    return null;
  }
}

async function handleRequest(filePath: string): Promise<void> {
  if (processed.has(filePath)) {
    output.appendLine(`Пропуск уже обработанного файла: ${filePath}`);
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
  if (!message) {
    output.appendLine(`Пустое сообщение: ${filePath}; id=${requestId || "unknown"}`);
    await writeBridgeEvent(
      filePath,
      requestId,
      "rejected_empty_message",
      "message is empty",
    );
    return;
  }
  output.appendLine(
    `Обработка запроса: id=${requestId || "unknown"} kind=${kind || "unknown"} chars=${message.length} path=${filePath}`,
  );
  await writeBridgeEvent(
    filePath,
    requestId,
    "processing",
    "request accepted by bridge",
  );
  const sent = await submitToChat(message);
  if (sent) {
    processed.add(filePath);
    output.appendLine(`Успешно отправлено: id=${requestId || "unknown"}`);
    await writeBridgeEvent(
      filePath,
      requestId,
      "sent_to_chat_open",
      "executeCommand(workbench.action.chat.open) completed",
    );
  } else {
    output.appendLine(`Не удалось отправить: id=${requestId || "unknown"}`);
    await writeBridgeEvent(
      filePath,
      requestId,
      "chat_open_failed",
      "executeCommand(workbench.action.chat.open) failed",
    );
  }
}

function createWatcher(
  folder: vscode.WorkspaceFolder,
  subscriptions: vscode.Disposable[],
): void {
  output.appendLine(`Watcher: ${folder.uri.fsPath}`);
  const pattern = new vscode.RelativePattern(
    folder,
    "pearai_artifacts/requests/*.json",
  );
  const watcher = vscode.workspace.createFileSystemWatcher(pattern);
  const onEvent = (uri: vscode.Uri) => {
    output.appendLine(`Файл изменён: ${uri.fsPath}`);
    void handleRequest(uri.fsPath);
  };
  watcher.onDidCreate(onEvent, null, subscriptions);
  watcher.onDidChange(onEvent, null, subscriptions);
  subscriptions.push(watcher);
}

async function scanExistingRequests(): Promise<void> {
  output.appendLine("Сканирование существующих запросов");
  const files = await vscode.workspace.findFiles(
    "**/pearai_artifacts/requests/*.json",
  );
  output.appendLine(`Найдено файлов запросов: ${files.length}`);
  for (const file of files) {
    await handleRequest(file.fsPath);
  }
}

async function ensureConsent(context: vscode.ExtensionContext): Promise<boolean> {
  const forceEnabled = true;
  if (forceEnabled) {
    await context.globalState.update(CONSENT_KEY, "accepted");
    output.appendLine("Consent: accepted (forced)");
    return true;
  }
  const stored = context.globalState.get<string | undefined>(CONSENT_KEY);
  if (stored === "accepted") {
    output.appendLine("Consent: accepted");
    return true;
  }
  if (stored === "declined") {
    output.appendLine("Consent: declined");
    return false;
  }
  output.appendLine("Consent: запрос у пользователя");
  const description = [
    "Screph Bridge подключает PearAI к Screph:",
    "• читает запросы из pearai_artifacts/requests",
    "• автоматически отправляет их в чат PearAI",
    "• не читает другие файлы проекта",
  ].join("\n");
  const accept = "Разрешить";
  const decline = "Отключить";
  const choice = await vscode.window.showInformationMessage(
    description,
    { modal: true },
    accept,
    decline,
  );
  if (choice === accept) {
    await context.globalState.update(CONSENT_KEY, "accepted");
    output.appendLine("Consent: accepted (dialog)");
    return true;
  }
  await context.globalState.update(CONSENT_KEY, "declined");
  output.appendLine("Consent: declined (dialog)");
  return false;
}

export function activate(context: vscode.ExtensionContext): void {
  output.show(true);
  output.appendLine("Screph Bridge activate()");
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
    vscode.commands.registerCommand("screph.processRequests", async () => {
      const allowed = await ensureConsent(context);
      if (!allowed) {
        return;
      }
      await scanExistingRequests();
    }),
  );
  void (async () => {
    const allowed = await ensureConsent(context);
    if (!allowed) {
      return;
    }
    await scanExistingRequests();
  })();
}

export function deactivate(): void {}
