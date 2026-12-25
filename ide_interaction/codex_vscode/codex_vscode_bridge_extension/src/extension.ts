import * as vscode from "vscode";
import { createHash, randomUUID } from "crypto";
import { TextDecoder } from "util";
import { promises as fs } from "fs";
import { createReadStream } from "fs";
import { renderJsonMarkdown, readableResourceId } from "./readableDocuments";
import { CV_INDEX_ROLE, CV_DELIVERY_ROLES, MAX_CV_RESOURCE_BYTES, validateFrozenCvDelivery } from "./cvResources";
import * as http from "http";
import * as https from "https";
import * as path from "path";
import { loadProjectFiles, projectPathKey } from "./projectFiles";

const processed = new Set<string>();
const processedOrder: string[] = [];
const inFlight = new Set<string>();
const workspaceWatchers = new Map<string, vscode.FileSystemWatcher>();
const fileWrites = new Map<string, Promise<void>>();
// Clear must win over delayed watcher/validation callbacks.  A request key
// remains cancelled while tracked; durable final markers remain authoritative
// after bounded in-memory tracking evicts an old key.
const cancelled = new Set<string>();
const cancelledOrder: string[] = [];
const watcherAdmissionQueue = new Map<
  string,
  { filePath: string; source: QueueSource }
>();
let watcherAdmissionWorkers = 0;
let watcherAdmissionOverflowWarned = false;
const bridgeStateWriteFailures = new Set<string>();
const LOG_CHANNEL = "Screph Codex Bridge";
const output = vscode.window.createOutputChannel(LOG_CHANNEL);
const KNOWN_CODEX_EXTENSION_IDS = ["openai.chatgpt"];
const codexActivationPromises = new Map<string, Thenable<unknown>>();
const CODEX_OPEN_SIDEBAR_COMMAND = "chatgpt.openSidebar";
const CODEX_NEW_CHAT_COMMAND = "chatgpt.newChat";
const CODEX_ADD_FILE_COMMAND = "chatgpt.addFileToThread";
const CODEX_ADD_FILES_COMMAND = "chatgpt.addFilesToThread";
const CODEX_COMMAND_SURFACE_TIMEOUT_MS = 90_000;
const CODEX_COMMAND_SURFACE_POLL_MS = 1_000;
const CODEX_COMMAND_RETRY_TIMEOUT_MS = 45_000;
const CODEX_COMMAND_RETRY_POLL_MS = 750;
const CODEX_EXTENSION_ACTIVATE_TIMEOUT_MS = 15_000;
const CODEX_COMMAND_ATTEMPT_TIMEOUT_MS = 12_000;
const CODEX_OPEN_SIDEBAR_TOTAL_TIMEOUT_MS = 60_000;
const CODEX_OPEN_SIDEBAR_ATTEMPT_TIMEOUT_MS = 10_000;
const CODEX_FOCUS_SIDEBAR_TOTAL_TIMEOUT_MS = 30_000;
const CODEX_SIDEBAR_SETTLE_ACTIVE_MS = 1_500;
const CODEX_SIDEBAR_SETTLE_AFTER_ACTIVATION_MS = 5_000;
const CODEX_POST_ATTACH_SETTLE_MS = 750;
const BRIDGE_EXTENSION_VERSION = "0.0.28";
const MAX_ATTACHMENT_COUNT = 64;
const MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024;
const ATTACHMENT_HASH_CHUNK_BYTES = 1024 * 1024;
const MAX_REQUEST_BYTES = 4 * 1024 * 1024;
const MAX_PENDING_REQUESTS = 128;
const MAX_STARTUP_SCAN_REQUESTS = 256;
const MAX_STARTUP_DIRECTORY_ENTRIES = 1024;
const MAX_WATCHER_ADMISSION_QUEUE = 512;
const MAX_WATCHER_ADMISSION_WORKERS = 4;
const MAX_TRACKED_TERMINAL_KEYS = 4096;
const BRIDGE_WINDOW_STARTED_AT_MS = Date.now();
const BRIDGE_STATE_FILENAME = "bridge_state.json";
const BRIDGE_STATE_HEARTBEAT_MS = 2_000;
const BRIDGE_PROTOCOL = "screph.codex_bridge.v1";
const BRIDGE_CAPABILITIES = [
  "safe_prompt_clipboard.v1",
] as const;
const AGENT_HANDOFF_TRANSPORT_SCHEMA = "screph.agent_handoff.transport.v2";
const AGENT_HANDOFF_TRANSPORT_DOCUMENT_SCHEMA =
  "https://screph.local/schemas/screph-agent-transport-2.1.0.schema.json";
const AGENT_HANDOFF_SCHEMA_VERSION = "2.0.0";
const SAFE_REQUEST_ID = /^[A-Za-z0-9][A-Za-z0-9_]{0,127}$/;
const READINESS_STRATEGY_SETTING = "screph.codex.readiness.strategy";
const READINESS_FIXED_DELAY_MS_SETTING =
  "screph.codex.readiness.fixedDelayMs";

function rememberBoundedKey(
  values: Set<string>,
  order: string[],
  key: string,
): void {
  if (values.has(key)) {
    return;
  }
  values.add(key);
  order.push(key);
  while (order.length > MAX_TRACKED_TERMINAL_KEYS) {
    const evicted = order.shift();
    if (evicted) {
      values.delete(evicted);
    }
  }
}

function forgetBoundedKey(
  values: Set<string>,
  order: string[],
  key: string,
): void {
  values.delete(key);
  let index = order.indexOf(key);
  while (index >= 0) {
    order.splice(index, 1);
    index = order.indexOf(key);
  }
}

function markProcessed(key: string): void {
  rememberBoundedKey(processed, processedOrder, key);
}

function markCancelled(key: string): void {
  rememberBoundedKey(cancelled, cancelledOrder, key);
}

function forgetProcessed(key: string): void {
  forgetBoundedKey(processed, processedOrder, key);
}

function forgetCancelled(key: string): void {
  forgetBoundedKey(cancelled, cancelledOrder, key);
}

const PENDING_BRIDGE_STATUSES = new Set([
  "pending_user_send",
  "pending_codex_readiness_unconfirmed",
  "sending_to_codex",
]);

const ACTIVE_BRIDGE_STATUSES = new Set([
  "processing",
  "sending_to_codex",
]);

const FINAL_BRIDGE_STATUSES = new Set([
  "context_attached_prompt_copied_for_user",
  "cancelled_user",
  "failed_attachment_missing",
  "failed_attach_file_command",
  "failed_attach_files_command",
  "failed_copy_prompt",
  "failed_codex_commands_unavailable",
  "failed_missing_codex_file_command",
  "failed_missing_codex_sidebar_command",
  "failed_open_codex_sidebar",
  "failed_no_codex_attachments",
  "failed_read_request",
  "failed_invalid_json",
  "failed_request_too_large",
  "failed_pending_queue_full",
  "failed_invalid_request_id",
  "failed_workspace_mismatch",
  "failed_attachment_outside_workspace",
  "failed_invalid_attachment_manifest",
  "failed_attachment_changed",
  "failed_scan_requests",
  "failed_invalid_agent_handoff_v2",
  "failed_unexpected_bridge_error",
  "rejected_empty_message",
]);

const NON_RETRYABLE_PREPARATION_STATUSES = new Set([
  "failed_attach_file_command",
  "failed_attach_files_command",
  "failed_copy_prompt",
  "failed_request_too_large",
  "failed_pending_queue_full",
  "failed_attachment_changed",
  "failed_attachment_outside_workspace",
  "failed_invalid_attachment_manifest",
  "failed_invalid_agent_handoff_v2",
  "failed_invalid_request_id",
  "failed_workspace_mismatch",
]);

function userFacingBridgeFailure(
  status: string,
  details: string,
  options: {
    retryable: boolean;
    partialComposerPossible?: boolean;
  },
): string {
  if (
    !options.retryable
    || NON_RETRYABLE_PREPARATION_STATUSES.has(status)
  ) {
    return (
      "Screph Codex Bridge: task inputs or request contract are invalid or "
      + "changed. Review the details, return to Screph, and create a new task. "
      + (
        options.partialComposerPossible
          ? (
            "The current Codex composer may contain files from a partial "
            + "attempt; clear it or start a new Codex thread first. "
          )
          : ""
      )
      + details
    );
  }
  return (
    "Screph Codex Bridge: preparation failed. Retry is available only in "
    + `this VS Code session by clicking the Screph status item. ${details}`
  );
}

class BridgeError extends Error {
  readonly status: string;

  constructor(status: string, message: string) {
    super(message);
    this.name = "BridgeError";
    this.status = status;
  }
}

class CommandTimeoutError extends Error {
  readonly timeoutMs: number;

  constructor(label: string, timeoutMs: number) {
    super(`${label} timed out after ${timeoutMs} ms`);
    this.name = "CommandTimeoutError";
    this.timeoutMs = timeoutMs;
  }
}

type CommandSnapshot = {
  commands: string[];
  installedCodexExtensionIds: string[];
  activatedCodexExtensionIds: string[];
};

type CommandSnapshotOptions = {
  quiet?: boolean;
};

type SubmitResult = {
  status: string;
  attachedCount: number;
  details: string;
};

type ReadinessStrategy = "fixed_delay";

type ReadinessOptions = {
  strategy: ReadinessStrategy;
  fixedDelayMs: number;
  fixedDelayOriginalMs: number;
  fixedDelayElapsedSinceWindowLaunchMs: number;
  fixedDelayBridgeElapsedSinceWindowLaunchMs: number;
  fixedDelayStartedAtWindowLaunch: boolean;
  skipFixedDelayForExistingWindow: boolean;
  fixedDelayTimerSource: string;
};

type AttachmentManifestEntry = {
  path: string;
  sha256: string;
  size_bytes: number;
};

type PendingRequest = {
  key: string;
  filePath: string;
  requestId: string;
  kind: string;
  projectLabel?: string;
  workspace: string;
  message: string;
  composerMessage: string;
  attachments: string[];
  attachmentManifest: AttachmentManifestEntry[];
  screphLogEndpoint: string;
  queuedAt: number;
  attempts: number;
  readiness: ReadinessOptions;
  agentHandoffV2: AgentHandoffV2 | null;
  lastError?: string;
  pendingFinalEvent?: {
    status: string;
    details: string;
    agentHandoffV2: AgentHandoffV2 | null;
  };
};

type BridgeEventMetadata = {
  kind?: string;
  attempt?: number;
  attachmentCount?: number;
};

type HandoffAttachment = {
  resource_id: string;
  role: string;
  path: string;
  uri: string;
  media_type: string;
  load_policy: string;
  required: boolean;
  sha256: string;
  size_bytes: number;
};

type AgentHandoffV2 = {
  schema: string;
  schema_version: string;
  adapter_profile_id: string;
  adapter_profile_version: string;
  delivery_id: string;
  task_id: string;
  task_sha256_bytes: string;
  generation_id: string;
  manifest_sha256_bytes: string;
  workspace: string;
  request_path: string;
  bundle_path: string;
  bundle_sha256_bytes: string;
  attachments: HandoffAttachment[];
  visual_evidence_policy: string;
  maximum_state: string;
  projection_strategy_id: string;
  projection_strategy_version: string;
  request_id: string;
  delivery_state: string;
};

type QueueSource = "startup" | "watcher" | "manual_scan";

type ScrephLogLevel = "debug" | "info" | "warning" | "error";

type ScrephLogContext = {
  endpoint: string;
  requestId: string;
  requestPath: string;
  workspace: string;
  kind: string;
};

type CommandRetryOptions = {
  attemptTimeoutMs?: number;
  totalTimeoutMs?: number;
  pollMs?: number;
  beforeAttempt?: () => Promise<void>;
};

type FixedDelayCountdownStatus = {
  requestId: string;
  trigger: string;
  deadlineMs: number;
  totalMs: number;
  timerSource: string;
};

const pendingRequests = new Map<string, PendingRequest>();
let pendingStatusItem: vscode.StatusBarItem | null = null;
let sendingKey: string | null = null;
let fixedDelayCountdownStatus: FixedDelayCountdownStatus | null = null;
let fixedDelayCountdownTimer: ReturnType<typeof setInterval> | null = null;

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

function normalizeInteger(
  value: unknown,
  fallback: number,
  minimum: number,
  maximum: number,
): number {
  const parsed = Number.parseInt(String(value ?? ""), 10);
  const usable = Number.isFinite(parsed) ? parsed : fallback;
  return Math.max(minimum, Math.min(usable, maximum));
}

function normalizeBoolean(value: unknown, fallback: boolean): boolean {
  if (typeof value === "boolean") {
    return value;
  }
  if (typeof value === "string") {
    const normalized = value.trim().toLowerCase();
    if (["1", "true", "yes", "on"].includes(normalized)) {
      return true;
    }
    if (["0", "false", "no", "off"].includes(normalized)) {
      return false;
    }
  }
  return fallback;
}

function normalizeReadinessStrategy(
  value: unknown,
  fallback: ReadinessStrategy,
): ReadinessStrategy {
  const normalized = String(value || "").trim().toLowerCase();
  if (normalized === "fixed_delay") {
    return "fixed_delay";
  }
  return fallback;
}

function getConfiguredReadinessOptions(): ReadinessOptions {
  const config = vscode.workspace.getConfiguration();
  return {
    strategy: normalizeReadinessStrategy(
      config.get<string>(READINESS_STRATEGY_SETTING, "fixed_delay"),
      "fixed_delay",
    ),
    fixedDelayMs: normalizeInteger(
      config.get<number>(READINESS_FIXED_DELAY_MS_SETTING, 5_000),
      5_000,
      0,
      60_000,
    ),
    fixedDelayOriginalMs: 0,
    fixedDelayElapsedSinceWindowLaunchMs: 0,
    fixedDelayBridgeElapsedSinceWindowLaunchMs: 0,
    fixedDelayStartedAtWindowLaunch: false,
    skipFixedDelayForExistingWindow: false,
    fixedDelayTimerSource: "",
  };
}

function getRequestReadinessOptions(payload: any): ReadinessOptions {
  const defaults = getConfiguredReadinessOptions();
  const raw = payload?.bridge_options || {};
  return {
    strategy: normalizeReadinessStrategy(
      raw?.readiness_strategy,
      defaults.strategy,
    ),
    fixedDelayMs: normalizeInteger(
      raw?.readiness_fixed_delay_ms,
      defaults.fixedDelayMs,
      0,
      60_000,
    ),
    fixedDelayOriginalMs: normalizeInteger(
      raw?.readiness_fixed_delay_original_ms,
      defaults.fixedDelayOriginalMs,
      0,
      60_000,
    ),
    fixedDelayElapsedSinceWindowLaunchMs: normalizeInteger(
      raw?.readiness_fixed_delay_elapsed_since_window_launch_ms,
      defaults.fixedDelayElapsedSinceWindowLaunchMs,
      0,
      60_000,
    ),
    fixedDelayBridgeElapsedSinceWindowLaunchMs: normalizeInteger(
      raw?.readiness_fixed_delay_bridge_elapsed_since_window_launch_ms,
      defaults.fixedDelayBridgeElapsedSinceWindowLaunchMs,
      0,
      60_000,
    ),
    fixedDelayStartedAtWindowLaunch: normalizeBoolean(
      raw?.readiness_fixed_delay_started_at_window_launch,
      defaults.fixedDelayStartedAtWindowLaunch,
    ),
    skipFixedDelayForExistingWindow: normalizeBoolean(
      raw?.skip_fixed_delay_for_existing_window,
      defaults.skipFixedDelayForExistingWindow,
    ),
    fixedDelayTimerSource: String(
      raw?.readiness_fixed_delay_timer_source || defaults.fixedDelayTimerSource || "",
    ).trim(),
  };
}

function readinessOptionsForLog(options: ReadinessOptions): Record<string, unknown> {
  return {
    strategy: options.strategy,
    fixedDelayMs: options.fixedDelayMs,
    fixedDelayOriginalMs: options.fixedDelayOriginalMs,
    fixedDelayElapsedSinceWindowLaunchMs:
      options.fixedDelayElapsedSinceWindowLaunchMs,
    fixedDelayBridgeElapsedSinceWindowLaunchMs:
      options.fixedDelayBridgeElapsedSinceWindowLaunchMs,
    fixedDelayStartedAtWindowLaunch: options.fixedDelayStartedAtWindowLaunch,
    skipFixedDelayForExistingWindow: options.skipFixedDelayForExistingWindow,
    fixedDelayTimerSource: options.fixedDelayTimerSource,
  };
}

function bridgeWindowElapsedMs(): number {
  return Math.max(0, Date.now() - BRIDGE_WINDOW_STARTED_AT_MS);
}

function resolveFixedDelayAgainstBridgeWindowTimer(
  options: ReadinessOptions,
): ReadinessOptions {
  if (options.strategy !== "fixed_delay") {
    return options;
  }

  const originalDelayMs =
    options.fixedDelayOriginalMs > 0
      ? options.fixedDelayOriginalMs
      : options.fixedDelayMs;
  const bridgeElapsedMs = bridgeWindowElapsedMs();
  const incomingElapsedMs = options.fixedDelayStartedAtWindowLaunch
    ? options.fixedDelayElapsedSinceWindowLaunchMs
    : 0;
  const elapsedForComparisonMs = Math.max(incomingElapsedMs, bridgeElapsedMs);
  const remainingMs = Math.max(0, originalDelayMs - elapsedForComparisonMs);
  const source =
    bridgeElapsedMs >= incomingElapsedMs
      ? "bridge_extension_window_timer"
      : options.fixedDelayTimerSource || "screph_window_timer";

  return {
    ...options,
    fixedDelayMs: remainingMs,
    fixedDelayOriginalMs: originalDelayMs,
    fixedDelayElapsedSinceWindowLaunchMs: elapsedForComparisonMs,
    fixedDelayBridgeElapsedSinceWindowLaunchMs: bridgeElapsedMs,
    fixedDelayStartedAtWindowLaunch: true,
    skipFixedDelayForExistingWindow: remainingMs <= 0,
    fixedDelayTimerSource: source,
  };
}

function stringifyDetails(details: unknown): string {
  if (details === undefined || details === null || details === "") {
    return "";
  }
  if (typeof details === "string") {
    return details;
  }
  try {
    return JSON.stringify(details);
  } catch {
    return String(details);
  }
}

async function postScrephBridgeLog(
  context: ScrephLogContext | null,
  level: ScrephLogLevel,
  message: string,
  details?: unknown,
): Promise<void> {
  if (!context?.endpoint) {
    return;
  }

  let endpoint: URL;
  try {
    endpoint = new URL(context.endpoint);
  } catch (error) {
    output.appendLine(
      `Invalid Screph log endpoint: ${context.endpoint}; ${stringifyError(error)}`,
    );
    return;
  }

  const body = JSON.stringify({
    level,
    message,
    details: stringifyDetails(details),
    request_id: context.requestId || "unknown",
    request_path: context.requestPath,
    workspace: context.workspace,
    kind: context.kind,
    extension_version: BRIDGE_EXTENSION_VERSION,
  });
  const transport = endpoint.protocol === "https:" ? https : http;
  const options: http.RequestOptions = {
    method: "POST",
    hostname: endpoint.hostname,
    port: endpoint.port ? Number(endpoint.port) : undefined,
    path: `${endpoint.pathname}${endpoint.search}`,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Content-Length": Buffer.byteLength(body, "utf-8"),
    },
    timeout: 2000,
  };

  await new Promise<void>((resolve) => {
    let settled = false;
    const done = () => {
      if (!settled) {
        settled = true;
        resolve();
      }
    };
    const request = transport.request(options, (response) => {
      response.resume();
      response.on("end", done);
      response.on("error", done);
    });
    request.on("timeout", () => {
      request.destroy(new Error("Screph log endpoint timeout"));
    });
    request.on("error", (error) => {
      output.appendLine(
        `Failed to send the log to the Screph terminal: ${stringifyError(error)}`,
      );
      done();
    });
    request.write(body);
    request.end();
  });
}

async function logBridge(
  context: ScrephLogContext | null,
  level: ScrephLogLevel,
  message: string,
  details?: unknown,
): Promise<void> {
  const detailsText = stringifyDetails(details);
  output.appendLine(
    `[${level}] ${message}${detailsText ? `; ${detailsText}` : ""}`,
  );
  await postScrephBridgeLog(context, level, message, details);
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function withTimeout<T>(
  operation: PromiseLike<T>,
  timeoutMs: number,
  label: string,
): Promise<T> {
  let timeoutId: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      Promise.resolve(operation),
      new Promise<T>((_, reject) => {
        timeoutId = setTimeout(
          () => reject(new CommandTimeoutError(label, timeoutMs)),
          timeoutMs,
        );
      }),
    ]);
  } finally {
    if (timeoutId !== undefined) {
      clearTimeout(timeoutId);
    }
  }
}

function codexActivationPromise(
  extension: vscode.Extension<unknown>,
): Thenable<unknown> {
  const existing = codexActivationPromises.get(extension.id);
  if (existing) {
    return existing;
  }
  const promise = extension.activate();
  codexActivationPromises.set(extension.id, promise);
  Promise.resolve(promise).catch(() => {
    codexActivationPromises.delete(extension.id);
  });
  return promise;
}

function requestKey(filePath: string): string {
  const normalized = path.normalize(filePath);
  return process.platform === "win32" ? normalized.toLowerCase() : normalized;
}

function bridgeStatePath(folder: vscode.WorkspaceFolder): string {
  return path.join(
    folder.uri.fsPath,
    "codex_artifacts",
    BRIDGE_STATE_FILENAME,
  );
}

async function writeFileAtomic(
  targetPath: string,
  contents: string,
): Promise<void> {
  const key = requestKey(path.resolve(targetPath));
  const previous = fileWrites.get(key) || Promise.resolve();
  // Windows can reject overlapping replacements of the same destination.
  // Serialize that file only, preserving invocation order; a failed write is
  // still reported to its caller and must not poison subsequent publications.
  const operation = previous.catch(() => {}).then(() => publishFileAtomic(targetPath, contents));
  fileWrites.set(key, operation);
  try {
    await operation;
  } finally {
    if (fileWrites.get(key) === operation) fileWrites.delete(key);
  }
}

async function publishFileAtomic(
  targetPath: string,
  contents: string,
): Promise<void> {
  const tempPath = `${targetPath}.${randomUUID()}.tmp`;
  const stream = await fs.open(tempPath, "wx");
  try {
    try {
      await stream.writeFile(contents, "utf-8");
      await stream.sync();
    } finally {
      await stream.close();
    }
    await fs.rename(tempPath, targetPath);
  } finally {
    try {
      await fs.unlink(tempPath);
    } catch {
      // The rename normally removes the temp path; ignore ENOENT and keep the
      // original write error, if any.
    }
  }
}

async function writeBridgeWindowState(
  folder: vscode.WorkspaceFolder,
  reason: string,
): Promise<void> {
  const statePath = bridgeStatePath(folder);
  const nowMs = Date.now();
  const payload = {
    schema: "screph.codex.bridge_window_state.v1",
    extension_version: BRIDGE_EXTENSION_VERSION,
    protocol: BRIDGE_PROTOCOL,
    capabilities: [...BRIDGE_CAPABILITIES],
    workspace: folder.uri.fsPath,
    bridge_window_started_at_epoch_ms: BRIDGE_WINDOW_STARTED_AT_MS,
    bridge_window_started_at_iso: new Date(
      BRIDGE_WINDOW_STARTED_AT_MS,
    ).toISOString(),
    last_heartbeat_epoch_ms: nowMs,
    last_heartbeat_iso: new Date(nowMs).toISOString(),
    bridge_window_elapsed_ms: Math.max(0, nowMs - BRIDGE_WINDOW_STARTED_AT_MS),
    pid: process.pid,
    reason,
  };
  try {
    await fs.mkdir(path.dirname(statePath), { recursive: true });
    await writeFileAtomic(statePath, JSON.stringify(payload, null, 2));
    bridgeStateWriteFailures.delete(requestKey(statePath));
  } catch (error) {
    const details = `Failed to write the Codex bridge window state ${statePath}: ${stringifyError(error)}`;
    const failureKey = requestKey(statePath);
    if (!bridgeStateWriteFailures.has(failureKey)) {
      bridgeStateWriteFailures.add(failureKey);
      output.appendLine(details);
      void vscode.window.showWarningMessage(`Screph Codex Bridge: ${details}`);
    }
  }
}

async function writeBridgeWindowStates(reason: string): Promise<void> {
  const folders = vscode.workspace.workspaceFolders || [];
  for (const folder of folders) {
    await writeBridgeWindowState(folder, reason);
  }
}

function startBridgeWindowStateHeartbeat(
  context: vscode.ExtensionContext,
): void {
  void writeBridgeWindowStates("activate");
  const timer = setInterval(() => {
    void writeBridgeWindowStates("heartbeat");
  }, BRIDGE_STATE_HEARTBEAT_MS);
  context.subscriptions.push(new vscode.Disposable(() => clearInterval(timer)));
}

function bridgeEventId(requestPath: string, requestId: string): string {
  const requestedId = requestId.trim();
  if (requestedId && SAFE_REQUEST_ID.test(requestedId)) {
    return requestedId;
  }
  const filenameId = path.basename(requestPath, ".json").trim();
  if (!requestedId && SAFE_REQUEST_ID.test(filenameId)) {
    return filenameId;
  }
  // Invalid IDs still need a bounded diagnostic marker, but must never
  // influence a filesystem path.  Hash the already scoped request path.
  return `invalid_${createHash("sha256").update(requestPath).digest("hex").slice(0, 32)}`;
}

function bridgeMarkerPath(requestPath: string, requestId: string): string {
  const requestsDir = path.dirname(requestPath);
  const artifactsDir = path.dirname(requestsDir);
  const responsesDir = path.join(artifactsDir, "responses");
  const safeId = bridgeEventId(requestPath, requestId);
  return path.join(responsesDir, `${safeId}.bridge.json`);
}

async function writeBridgeEvent(
  requestPath: string,
  requestId: string,
  status: string,
  details: string,
  agentHandoffV2: AgentHandoffV2 | null = null,
  metadata: BridgeEventMetadata | null = null,
): Promise<boolean> {
  try {
    const markerPath = bridgeMarkerPath(requestPath, requestId);
    await fs.mkdir(path.dirname(markerPath), { recursive: true });
    const safeId = bridgeEventId(requestPath, requestId);
    const payload: Record<string, unknown> = {
      id: safeId,
      status,
      details,
      request_path: requestPath,
      timestamp: new Date().toISOString(),
      bridge_version: BRIDGE_EXTENSION_VERSION,
    };
    if (metadata?.kind) {
      payload.kind = metadata.kind;
    }
    if (Number.isSafeInteger(metadata?.attempt) && Number(metadata?.attempt) >= 0) {
      payload.attempt = Number(metadata?.attempt);
    }
    if (
      Number.isSafeInteger(metadata?.attachmentCount)
      && Number(metadata?.attachmentCount) >= 0
    ) {
      payload.attachment_count = Number(metadata?.attachmentCount);
    }
    if (agentHandoffV2) {
      payload.agent_handoff_v2 = agentHandoffV2;
    }
    await writeFileAtomic(markerPath, JSON.stringify(payload, null, 2));
    return true;
  } catch (error) {
    output.appendLine(
      `Failed to write the bridge response for ${requestPath}: ${stringifyError(error)}`,
    );
    return false;
  }
}

async function readBridgeStatus(
  requestPath: string,
  requestId: string,
): Promise<string> {
  const markerPath = bridgeMarkerPath(requestPath, requestId);
  try {
    const raw = await fs.readFile(markerPath, "utf-8");
    const data = JSON.parse(raw);
    return String(data?.status || "").trim();
  } catch {
    return "";
  }
}

function isPendingBridgeStatus(status: string): boolean {
  return PENDING_BRIDGE_STATUSES.has(status);
}

function isFinalBridgeStatus(status: string): boolean {
  if (!status) {
    return false;
  }
  if (FINAL_BRIDGE_STATUSES.has(status)) {
    return true;
  }
  return !ACTIVE_BRIDGE_STATUSES.has(status) && !PENDING_BRIDGE_STATUSES.has(status);
}

async function requestAlreadyHandled(
  requestPath: string,
  requestId: string,
): Promise<boolean> {
  const status = await readBridgeStatus(requestPath, requestId);
  return isFinalBridgeStatus(status);
}

function pendingEventMetadata(
  request: PendingRequest,
  overrides: BridgeEventMetadata = {},
): BridgeEventMetadata {
  return {
    kind: request.kind,
    attempt: request.attempts,
    attachmentCount: request.attachments.length,
    ...overrides,
  };
}

function hasCommand(snapshot: CommandSnapshot, command: string): boolean {
  return snapshot.commands.includes(command);
}

async function getCommandSnapshot(
  context: ScrephLogContext | null,
  options: CommandSnapshotOptions = {},
): Promise<CommandSnapshot> {
  const installedCodexExtensionIds: string[] = [];
  const activatedCodexExtensionIds: string[] = [];
  const quiet = Boolean(options.quiet);

  for (const extensionId of KNOWN_CODEX_EXTENSION_IDS) {
    const extension = vscode.extensions.getExtension(extensionId);
    if (!extension) {
      if (!quiet) {
        await logBridge(context, "error", "The Codex extension is not installed", {
          extensionId,
        });
      }
      continue;
    }

    installedCodexExtensionIds.push(extensionId);
    if (extension.isActive) {
      if (!quiet) {
        await logBridge(context, "debug", "The Codex extension is already active", {
          extensionId,
        });
      }
      continue;
    }

    try {
      if (!quiet) {
        await logBridge(context, "info", "Activating the Codex extension", {
          extensionId,
        });
      }
      await withTimeout(
        codexActivationPromise(extension),
        CODEX_EXTENSION_ACTIVATE_TIMEOUT_MS,
        `Activating the Codex extension ${extensionId}`,
      );
      activatedCodexExtensionIds.push(extensionId);
    } catch (error) {
      if (!quiet) {
        await logBridge(context, "error", "Failed to activate the Codex extension", {
          extensionId,
          error: stringifyError(error),
        });
      }
    }
  }

  return {
    commands: await vscode.commands.getCommands(true),
    installedCodexExtensionIds,
    activatedCodexExtensionIds,
  };
}

async function logCommandAvailability(
  context: ScrephLogContext | null,
  snapshot: CommandSnapshot,
): Promise<void> {
  const required = [
    CODEX_OPEN_SIDEBAR_COMMAND,
    CODEX_NEW_CHAT_COMMAND,
    CODEX_ADD_FILE_COMMAND,
    CODEX_ADD_FILES_COMMAND,
  ];
  const available = required
    .map((command) => `${command}=${hasCommand(snapshot, command) ? "yes" : "no"}`)
    .join(", ");
  await logBridge(context, "info", "Codex/Chat commands", {
    available,
    installedCodexExtensionIds: snapshot.installedCodexExtensionIds,
    activatedCodexExtensionIds: snapshot.activatedCodexExtensionIds,
  });
}

function hasFileAttachmentCommand(snapshot: CommandSnapshot): boolean {
  return (
    hasCommand(snapshot, CODEX_ADD_FILE_COMMAND)
    || hasCommand(snapshot, CODEX_ADD_FILES_COMMAND)
  );
}

function getMissingCodexCommandSurface(snapshot: CommandSnapshot): string[] {
  const missing: string[] = [];
  if (!hasCommand(snapshot, CODEX_OPEN_SIDEBAR_COMMAND)) {
    missing.push(CODEX_OPEN_SIDEBAR_COMMAND);
  }
  if (!hasFileAttachmentCommand(snapshot)) {
    missing.push(`${CODEX_ADD_FILE_COMMAND} or ${CODEX_ADD_FILES_COMMAND}`);
  }
  return missing;
}

function describeCodexCommandSurface(
  snapshot: CommandSnapshot | null,
  missing: string[],
): string {
  if (!snapshot) {
    return `missing=${missing.join(", ") || "unknown"}`;
  }
  return [
    `missing=${missing.join(", ") || "none"}`,
    `installed=${snapshot.installedCodexExtensionIds.join(", ") || "none"}`,
    `activated=${snapshot.activatedCodexExtensionIds.join(", ") || "none"}`,
    `${CODEX_OPEN_SIDEBAR_COMMAND}=${hasCommand(snapshot, CODEX_OPEN_SIDEBAR_COMMAND) ? "yes" : "no"}`,
    `${CODEX_ADD_FILE_COMMAND}=${hasCommand(snapshot, CODEX_ADD_FILE_COMMAND) ? "yes" : "no"}`,
    `${CODEX_ADD_FILES_COMMAND}=${hasCommand(snapshot, CODEX_ADD_FILES_COMMAND) ? "yes (undocumented fallback)" : "no"}`,
  ].join("; ");
}

async function waitForCodexCommandSurface(
  context: ScrephLogContext | null,
  timeoutMs = CODEX_COMMAND_SURFACE_TIMEOUT_MS,
): Promise<CommandSnapshot> {
  const deadline = Date.now() + timeoutMs;
  let attempt = 0;
  let lastSnapshot: CommandSnapshot | null = null;
  let lastMissing: string[] = [];
  const activatedDuringWait = new Set<string>();

  await logBridge(context, "info", "Waiting for the Codex commands in VS Code", {
    timeoutMs,
  });

  while (Date.now() <= deadline) {
    attempt += 1;
    const snapshot = await getCommandSnapshot(context, { quiet: attempt > 1 });
    for (const extensionId of snapshot.activatedCodexExtensionIds) {
      activatedDuringWait.add(extensionId);
    }
    const missing = getMissingCodexCommandSurface(snapshot);
    lastSnapshot = snapshot;
    lastMissing = missing;

    if (!missing.length) {
      await logBridge(context, "info", "The Codex command surface is available", {
        attempt,
        details: describeCodexCommandSurface(snapshot, missing),
        activatedDuringWait: Array.from(activatedDuringWait),
      });
      return {
        ...snapshot,
        activatedCodexExtensionIds: Array.from(activatedDuringWait),
      };
    }

    if (attempt === 1 || attempt % 5 === 0) {
      await logBridge(context, "info", "The Codex commands are not available yet", {
        attempt,
        details: describeCodexCommandSurface(snapshot, missing),
      });
    }
    await delay(CODEX_COMMAND_SURFACE_POLL_MS);
  }

  throw new BridgeError(
    "failed_codex_commands_unavailable",
    `The Codex commands did not become available within ${timeoutMs} ms: ${describeCodexCommandSurface(lastSnapshot, lastMissing)}`,
  );
}

async function executeCodexCommandWithRetry(
  command: string,
  args: unknown[],
  label: string,
  context: ScrephLogContext | null,
  options: CommandRetryOptions = {},
): Promise<void> {
  const totalTimeoutMs = options.totalTimeoutMs ?? CODEX_COMMAND_RETRY_TIMEOUT_MS;
  const attemptTimeoutMs =
    options.attemptTimeoutMs ?? CODEX_COMMAND_ATTEMPT_TIMEOUT_MS;
  const pollMs = options.pollMs ?? CODEX_COMMAND_RETRY_POLL_MS;
  const deadline = Date.now() + totalTimeoutMs;
  let attempt = 0;
  let lastError = "";

  while (Date.now() <= deadline) {
    attempt += 1;
    try {
      if (options.beforeAttempt) {
        await options.beforeAttempt();
      }
      await withTimeout(
        vscode.commands.executeCommand(command, ...args),
        attemptTimeoutMs,
        `${label} (${command})`,
      );
      if (attempt > 1) {
        await logBridge(context, "info", `${label}: the command succeeded after a retry`, {
          command,
          attempt,
        });
      }
      return;
    } catch (error) {
      lastError = stringifyError(error);
      if (error instanceof BridgeError) {
        throw error;
      }
      if (error instanceof CommandTimeoutError) {
        await logBridge(context, "error", `${label}: the Codex command hung`, {
          command,
          attempt,
          attemptTimeoutMs,
          error: lastError,
        });
        throw error;
      }
      if (Date.now() > deadline) {
        break;
      }
      await logBridge(context, "warning", `${label}: Codex has not accepted the command yet`, {
        command,
        attempt,
        error: lastError,
      });
      await delay(pollMs);
    }
  }

  throw new Error(
    `${command} failed after ${attempt} attempts: ${lastError || "unknown error"}`,
  );
}

async function openCodexSidebarWithRetry(
  label: string,
  context: ScrephLogContext | null,
  totalTimeoutMs: number,
): Promise<void> {
  await logBridge(context, "info", label, {
    command: CODEX_OPEN_SIDEBAR_COMMAND,
    totalTimeoutMs,
  });
  await executeCodexCommandWithRetry(
    CODEX_OPEN_SIDEBAR_COMMAND,
    [],
    label,
    context,
    {
      attemptTimeoutMs: CODEX_OPEN_SIDEBAR_ATTEMPT_TIMEOUT_MS,
      totalTimeoutMs,
      pollMs: 1_000,
    },
  );
}

async function waitForUnverifiedSidebarSettle(
  snapshot: CommandSnapshot,
  context: ScrephLogContext | null,
): Promise<void> {
  const settleMs =
    snapshot.activatedCodexExtensionIds.length > 0
      ? CODEX_SIDEBAR_SETTLE_AFTER_ACTIVATION_MS
      : CODEX_SIDEBAR_SETTLE_ACTIVE_MS;
  await logBridge(
    context,
    "info",
    "Waiting for the first load of the Codex sidebar before passing the context",
    {
      settleMs,
      activatedCodexExtensionIds: snapshot.activatedCodexExtensionIds,
      webviewReady: "not_proven_by_public_api",
    },
  );
  await delay(settleMs);
}

async function waitForCodexReadiness(
  options: ReadinessOptions,
  snapshot: CommandSnapshot,
  context: ScrephLogContext | null,
): Promise<string> {
  await waitForUnverifiedSidebarSettle(snapshot, context);
  const effectiveOptions = resolveFixedDelayAgainstBridgeWindowTimer(options);

  if (effectiveOptions.skipFixedDelayForExistingWindow) {
    await logBridge(context, "info", "Codex readiness fixed-delay skipped for existing window", {
      ...readinessOptionsForLog(effectiveOptions),
      webviewReady: "existing_window_startup_delay_elapsed",
    });
    return "fixed_delay_skipped_existing_window";
  }

  await logBridge(context, "warning", "Codex readiness fixed-delay countdown", {
    ...readinessOptionsForLog(effectiveOptions),
    webviewReady: "delay_only",
  });
  await delayWithStatusCountdown(
    effectiveOptions.fixedDelayMs,
    context,
    effectiveOptions,
  );
  return `fixed_delay_${effectiveOptions.fixedDelayMs}ms`;
}

function normalizeKind(rawKind: unknown): string {
  return String(rawKind || "").trim();
}

function normalizeLocalBridgeLogEndpoint(rawEndpoint: unknown): string {
  const endpoint = String(rawEndpoint || "").trim();
  if (!endpoint) {
    return "";
  }
  try {
    const parsed = new URL(endpoint);
    const hostname = parsed.hostname.toLowerCase();
    const isLoopback = (
      hostname === "127.0.0.1"
      || hostname === "localhost"
      || hostname === "::1"
    );
    if (
      parsed.protocol !== "http:"
      || !isLoopback
      || Boolean(parsed.username)
      || Boolean(parsed.password)
      || parsed.pathname !== "/codex-bridge-log"
      || Boolean(parsed.search)
      || Boolean(parsed.hash)
    ) {
      return "";
    }
    return parsed.toString();
  } catch {
    return "";
  }
}

function createScrephLogContext(
  payload: any,
  requestPath: string,
  requestId: string,
  kind: string,
): ScrephLogContext | null {
  // Request files live in the workspace and must not become a generic
  // network-request primitive. Screph's sink is loopback-only and has one
  // fixed path, so reject every other endpoint before any fetch occurs.
  const endpoint = normalizeLocalBridgeLogEndpoint(
    payload?.screph_log_endpoint,
  );
  if (!endpoint) {
    return null;
  }
  return {
    endpoint,
    requestId: requestId || String(payload?.id || "").trim() || "unknown",
    requestPath,
    workspace: String(payload?.workspace || "").trim(),
    kind,
  };
}

function createScrephLogContextFromPending(
  request: PendingRequest,
): ScrephLogContext | null {
  if (!request.screphLogEndpoint) {
    return null;
  }
  return {
    endpoint: request.screphLogEndpoint,
    requestId: request.requestId || "unknown",
    requestPath: request.filePath,
    workspace: request.workspace,
    kind: request.kind,
  };
}

function normalizeAttachments(payload: any): string[] {
  const values: unknown[] = [];
  if (Array.isArray(payload?.attachments)) {
    values.push(...payload.attachments);
  }
  if (!payload?.agent_handoff_v2) {
    values.push(payload?.payload_path, payload?.guide_path, payload?.project_json);
  }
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

function normalizeAttachmentManifest(
  payload: any,
  attachments: string[],
): AttachmentManifestEntry[] {
  const raw = payload?.attachment_manifest;
  if (!Array.isArray(raw) || raw.length === 0) {
    throw new BridgeError(
      "failed_invalid_attachment_manifest",
      "attachment_manifest is required for every bridge attachment",
    );
  }
  if (
    raw.length > MAX_ATTACHMENT_COUNT
    || attachments.length > MAX_ATTACHMENT_COUNT
  ) {
    throw new BridgeError(
      "failed_invalid_attachment_manifest",
      `attachment count exceeds the bridge limit (${MAX_ATTACHMENT_COUNT})`,
    );
  }
  const attachmentKeys = new Set(attachments.map((item) => requestKey(item)));
  const seen = new Set<string>();
  const result: AttachmentManifestEntry[] = [];
  for (const item of raw) {
    const manifestPath = String(item?.path || "").trim();
    const sha256 = String(item?.sha256 || "").trim().toLowerCase();
    const sizeBytes = Number(item?.size_bytes);
    if (
      !manifestPath
      || !path.isAbsolute(manifestPath)
      || !/^[a-f0-9]{64}$/.test(sha256)
      || !Number.isSafeInteger(sizeBytes)
      || sizeBytes < 0
      || sizeBytes > MAX_ATTACHMENT_BYTES
    ) {
      throw new BridgeError(
        "failed_invalid_attachment_manifest",
        "attachment_manifest contains an invalid path, size, or sha256",
      );
    }
    const key = requestKey(manifestPath);
    if (seen.has(key)) {
      throw new BridgeError(
        "failed_invalid_attachment_manifest",
        `attachment_manifest contains a duplicate path: ${manifestPath}`,
      );
    }
    seen.add(key);
    result.push({
      path: manifestPath,
      sha256,
      size_bytes: sizeBytes,
    });
  }
  if (
    seen.size !== attachmentKeys.size
    || Array.from(attachmentKeys).some((key) => !seen.has(key))
  ) {
    throw new BridgeError(
      "failed_invalid_attachment_manifest",
      "attachment_manifest does not match the request attachments",
    );
  }
  return result;
}

async function hashAttachmentFile(
  filePath: string,
  expectedSizeBytes: number,
): Promise<string> {
  const handle = await fs.open(filePath, "r");
  const hash = createHash("sha256");
  const buffer = Buffer.allocUnsafe(ATTACHMENT_HASH_CHUNK_BYTES);
  let totalBytes = 0;
  try {
    while (true) {
      const result = await handle.read(buffer, 0, buffer.byteLength, null);
      if (result.bytesRead === 0) {
        break;
      }
      totalBytes += result.bytesRead;
      if (
        totalBytes > expectedSizeBytes
        || totalBytes > MAX_ATTACHMENT_BYTES
      ) {
        throw new Error("attachment grew while it was being hashed");
      }
      hash.update(buffer.subarray(0, result.bytesRead));
    }
  } finally {
    await handle.close();
  }
  if (totalBytes !== expectedSizeBytes) {
    throw new Error(
      `attachment changed while hashing (${totalBytes} != ${expectedSizeBytes})`,
    );
  }
  return hash.digest("hex");
}

function normalizeProjectLabel(value: unknown): string {
  const compact = String(value || "").replace(/\s+/g, " ").trim();
  if (!compact) {
    return "";
  }
  return path.basename(path.normalize(compact)).slice(0, 160);
}

function pathIsInside(root: string, candidate: string): boolean {
  const relative = path.relative(root, candidate);
  return (
    relative === ""
    || (
      relative !== ".."
      && !relative.startsWith(`..${path.sep}`)
      && !path.isAbsolute(relative)
    )
  );
}

async function requireOpenWorkspace(
  realWorkspace: string,
  status = "failed_workspace_mismatch",
): Promise<void> {
  for (const folder of vscode.workspace.workspaceFolders || []) {
    let candidate: string;
    try {
      candidate = await fs.realpath(folder.uri.fsPath);
    } catch {
      // An unavailable folder cannot authorize a request for another root.
      continue;
    }
    if (requestKey(candidate) === requestKey(realWorkspace)
        && (vscode.workspace.workspaceFolders || []).some(
          current => requestKey(current.uri.fsPath) === requestKey(folder.uri.fsPath),
        )) return;
  }
  throw new BridgeError(status, "Request workspace is not an open VS Code workspace");
}

async function validateRequestWorkspaceAndAttachments(
  requestPath: string,
  declaredWorkspace: string,
  attachments: string[],
  handoff: AgentHandoffV2 | null = null,
): Promise<void> {
  const sourcePaths = handoff ? (await loadHandoffProjectFiles(handoff)).sourcePaths : new Set<string>();
  if (!declaredWorkspace || !path.isAbsolute(declaredWorkspace)) {
    throw new BridgeError(
      "failed_workspace_mismatch",
      "request.workspace must be an absolute path",
    );
  }
  const normalizedRequest = path.normalize(path.resolve(requestPath));
  const requestsDir = path.dirname(normalizedRequest);
  const artifactsDir = path.dirname(requestsDir);
  const requestWorkspace = path.dirname(artifactsDir);
  const normalizedDeclaredWorkspace = path.normalize(
    path.resolve(declaredWorkspace),
  );
  if (
    path.basename(requestsDir) !== "requests"
    || path.basename(artifactsDir) !== "codex_artifacts"
    || !pathIsInside(requestWorkspace, normalizedDeclaredWorkspace)
    || !pathIsInside(normalizedDeclaredWorkspace, requestWorkspace)
  ) {
    throw new BridgeError(
      "failed_workspace_mismatch",
      "request path and declared workspace do not match",
    );
  }

  let realWorkspace = "";
  try {
    realWorkspace = await fs.realpath(requestWorkspace);
    const requestStats = await fs.lstat(normalizedRequest);
    const realRequest = await fs.realpath(normalizedRequest);
    if (
      requestStats.isSymbolicLink()
      || !requestStats.isFile()
      || !pathIsInside(realWorkspace, realRequest)
    ) {
      throw new Error("request must be a regular non-symlink workspace file");
    }
  } catch (error) {
    throw new BridgeError(
      "failed_workspace_mismatch",
      `request workspace cannot be verified: ${stringifyError(error)}`,
    );
  }

  await requireOpenWorkspace(realWorkspace);
  for (const attachment of attachments) {
    try {
      if (!path.isAbsolute(attachment)) {
        throw new Error("attachment path must be absolute");
      }
      const stats = await fs.lstat(attachment);
      const realAttachment = await fs.realpath(attachment);
      if (
        stats.isSymbolicLink()
        || !stats.isFile()
        || (!pathIsInside(realWorkspace, realAttachment) && !sourcePaths.has(projectPathKey(realAttachment)))
      ) {
        throw new Error(
          "attachment must be a regular non-symlink workspace file",
        );
      }
    } catch (error) {
      throw new BridgeError(
        "failed_attachment_outside_workspace",
        `unsafe attachment ${attachment}: ${stringifyError(error)}`,
      );
    }
  }
}

async function validateAttachmentManifestBeforeComposer(
  workspace: string,
  manifest: AttachmentManifestEntry[],
  handoff: AgentHandoffV2 | null = null,
): Promise<void> {
  const sourcePaths = handoff ? (await loadHandoffProjectFiles(handoff)).sourcePaths : new Set<string>();
  let realWorkspace = "";
  try {
    realWorkspace = await fs.realpath(workspace);
  } catch (error) {
    throw new BridgeError(
      "failed_attachment_changed",
      `workspace is unavailable before composer preparation: ${stringifyError(error)}`,
    );
  }
  await requireOpenWorkspace(realWorkspace);
  for (const entry of manifest) {
    let stats;
    let realAttachment = "";
    let actualSha256 = "";
    try {
      stats = await fs.lstat(entry.path);
      realAttachment = await fs.realpath(entry.path);
      if (
        stats.isSymbolicLink()
        || !stats.isFile()
        || (!pathIsInside(realWorkspace, realAttachment) && !sourcePaths.has(projectPathKey(realAttachment)))
      ) {
        throw new Error(
          "attachment is no longer a regular non-symlink workspace file",
        );
      }
      if (stats.size !== entry.size_bytes) {
        throw new Error(
          `attachment size changed (${stats.size} != ${entry.size_bytes})`,
        );
      }
      actualSha256 = await hashAttachmentFile(
        realAttachment,
        entry.size_bytes,
      );
    } catch (error) {
      throw new BridgeError(
        "failed_attachment_changed",
        `attachment changed before composer preparation: ${entry.path}; ${stringifyError(error)}`,
      );
    }
    if (actualSha256 !== entry.sha256) {
      throw new BridgeError(
        "failed_attachment_changed",
        `attachment hash changed before composer preparation: ${entry.path}`,
      );
    }
  }
}

function normalizeAgentHandoffV2(
  payload: any,
  requestId: string,
  workspace: string,
  attachments: string[],
  attachmentManifest: AttachmentManifestEntry[],
  requestPath: string,
): AgentHandoffV2 | null {
  const raw = payload?.agent_handoff_v2;
  if (raw === undefined || raw === null) {
    return null;
  }
  if (typeof raw !== "object" || Array.isArray(raw)) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 must be an object",
    );
  }
  const allowedFields = new Set([
    "schema",
    "schema_version",
    "adapter_profile_id",
    "adapter_profile_version",
    "delivery_id",
    "task_id",
    "task_sha256_bytes",
    "generation_id",
    "manifest_sha256_bytes",
    "workspace",
    "bundle_path",
    "bundle_sha256_bytes",
    "visual_evidence_policy",
    "maximum_state",
    "projection_strategy_id",
    "projection_strategy_version",
    "request_id",
  ]);
  const unknownFields = Object.keys(raw).filter(
    (key) => !allowedFields.has(key),
  );
  if (unknownFields.length || Object.keys(raw).length !== allowedFields.size) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      `agent_handoff_v2 has unknown or missing fields: ${unknownFields.join(", ")}`,
    );
  }
  const schema = String(raw.schema || "").trim();
  const schemaVersion = String(raw.schema_version || "").trim();
  const adapterProfileId = String(raw.adapter_profile_id || "").trim();
  const adapterProfileVersion = String(
    raw.adapter_profile_version || "",
  ).trim();
  const deliveryId = String(raw.delivery_id || "").trim();
  const taskId = String(raw.task_id || "").trim();
  const taskSha256Bytes = String(raw.task_sha256_bytes || "").trim();
  const generationId = String(raw.generation_id || "").trim();
  const manifestSha256Bytes = String(
    raw.manifest_sha256_bytes || "",
  ).trim();
  const normalizedWorkspace = String(workspace || "").trim();
  const declaredWorkspace = String(raw.workspace || "").trim();
  const bundlePath = String(raw.bundle_path || "").trim();
  const bundleSha256Bytes = String(raw.bundle_sha256_bytes || "").trim();
  const visualPolicy = String(raw.visual_evidence_policy || "").trim();
  const maximumState = String(raw.maximum_state || "").trim();
  const projectionStrategyId = String(
    raw.projection_strategy_id || "",
  ).trim();
  const projectionStrategyVersion = String(
    raw.projection_strategy_version || "",
  ).trim();
  const declaredRequestId = String(raw.request_id || "").trim();
  const opaqueId = /^[0-9A-HJKMNP-TV-Z]{26}$/;
  const digest = /^sha256:[0-9a-f]{64}$/;
  if (
    schema !== AGENT_HANDOFF_TRANSPORT_SCHEMA ||
    schemaVersion !== AGENT_HANDOFF_SCHEMA_VERSION ||
    adapterProfileId !== "codex_vscode_manual_bridge" ||
    adapterProfileVersion !== AGENT_HANDOFF_SCHEMA_VERSION ||
    !opaqueId.test(deliveryId) ||
    !opaqueId.test(taskId) ||
    !digest.test(taskSha256Bytes) ||
    !opaqueId.test(generationId) ||
    !digest.test(manifestSha256Bytes) ||
    !normalizedWorkspace ||
    !path.isAbsolute(normalizedWorkspace) ||
    !bundlePath ||
    !path.isAbsolute(bundlePath) ||
    !digest.test(bundleSha256Bytes) ||
    visualPolicy !== "inspect_when_needed" ||
    maximumState !== "prepared_for_user" ||
    ![
      "minimal_contract",
      "indexed_bundle",
      "contextual_resources",
      "simplified_documents",
    ].includes(projectionStrategyId) ||
    projectionStrategyVersion !== "1.1.0" ||
    declaredRequestId !== requestId
    || path.normalize(path.resolve(declaredWorkspace))
      !== path.normalize(path.resolve(normalizedWorkspace))
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 has missing or unsupported fields",
    );
  }
  const relative = path.relative(
    path.resolve(normalizedWorkspace),
    path.resolve(bundlePath),
  );
  if (
    relative === ".." ||
    relative.startsWith(`..${path.sep}`) ||
    path.isAbsolute(relative)
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 bundle_path is outside the workspace",
    );
  }
  const normalizedBundle = path.normalize(path.resolve(bundlePath));
  const genericManifestByPath = new Map(
    attachmentManifest.map((item) => [
      path.normalize(path.resolve(item.path)),
      item,
    ]),
  );
  const normalizedRequestAttachments = new Set(
    attachments.map((item) => path.normalize(path.resolve(item))),
  );
  if (
    normalizedRequestAttachments.size !== attachmentManifest.length ||
    !genericManifestByPath.has(normalizedBundle)
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 attachments do not match the generic manifest",
    );
  }
  const genericBundle = genericManifestByPath.get(normalizedBundle);
  if (
    !genericBundle ||
    `sha256:${genericBundle.sha256}` !== bundleSha256Bytes
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 bundle hash does not match attachment_manifest",
    );
  }
  const normalizedAttachments: HandoffAttachment[] = attachmentManifest.map(
    (item, index) => {
      const attachmentPath = path.normalize(path.resolve(item.path));
      const attachmentRelative = path.relative(
        path.resolve(normalizedWorkspace),
        attachmentPath,
      );
      return {
        resource_id: `startup_${index}`,
        role: attachmentPath === normalizedBundle
          ? "transport_bundle"
          : "startup_resource",
        path: attachmentPath,
        uri: `workspace://${attachmentRelative.split(path.sep).join("/")}`,
        media_type: "application/octet-stream",
        load_policy: "eager",
        required: true,
        sha256: item.sha256,
        size_bytes: item.size_bytes,
      };
    },
  );
  return {
    schema,
    schema_version: schemaVersion,
    adapter_profile_id: adapterProfileId,
    adapter_profile_version: adapterProfileVersion,
    delivery_id: deliveryId,
    task_id: taskId,
    task_sha256_bytes: taskSha256Bytes,
    generation_id: generationId,
    manifest_sha256_bytes: manifestSha256Bytes,
    workspace: normalizedWorkspace,
    request_path: path.resolve(requestPath),
    bundle_path: normalizedBundle,
    bundle_sha256_bytes: bundleSha256Bytes,
    attachments: normalizedAttachments,
    visual_evidence_policy: visualPolicy,
    maximum_state: maximumState,
    projection_strategy_id: projectionStrategyId,
    projection_strategy_version: projectionStrategyVersion,
    request_id: declaredRequestId,
    delivery_state: "materialized",
  };
}

async function loadHandoffProjectFiles(handoff: AgentHandoffV2) {
  try { return await loadProjectFiles(handoff); }
  catch (error) { throw new BridgeError("failed_invalid_agent_handoff_v2", stringifyError(error)); }
}

async function readVerifiedAgentHandoffV2Attachments(
  experiment: AgentHandoffV2,
  projectFiles?: Awaited<ReturnType<typeof loadProjectFiles>>,
): Promise<Map<string, Buffer>> {
  const selected = projectFiles || await loadHandoffProjectFiles(experiment);
  let realWorkspace = "";
  try {
    realWorkspace = await fs.realpath(experiment.workspace);
  } catch (error) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      `agent_handoff_v2 workspace is unavailable: ${stringifyError(error)}`,
    );
  }
  await requireOpenWorkspace(realWorkspace, "failed_invalid_agent_handoff_v2");
  try {
    const requestStats = await fs.lstat(experiment.request_path);
    if (requestStats.isSymbolicLink() || !requestStats.isFile()) {
      throw new Error("request must be a regular non-symlink file");
    }
    const realRequest = await fs.realpath(experiment.request_path);
    const requestRelative = path.relative(realWorkspace, realRequest);
    const requestParts = requestRelative.split(path.sep);
    if (
      requestParts.length !== 3 ||
      requestParts[0] !== "codex_artifacts" ||
      requestParts[1] !== "requests" ||
      requestRelative === ".." ||
      requestRelative.startsWith(`..${path.sep}`) ||
      path.isAbsolute(requestRelative)
    ) {
      throw new Error(
        "request is not inside the workspace codex_artifacts/requests directory",
      );
    }
  } catch (error) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      `agent_handoff_v2 request location is unauthorized: ${stringifyError(error)}`,
    );
  }
  const buffers = new Map<string, Buffer>();
  for (const attachment of experiment.attachments) {
    let stats;
    let realAttachment = "";
    try {
      stats = await fs.lstat(attachment.path);
      if (stats.isSymbolicLink() || !stats.isFile()) {
        throw new Error("attachment must be a regular non-symlink file");
      }
      realAttachment = await fs.realpath(attachment.path);
    } catch (error) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 attachment is unavailable: ${stringifyError(error)}`,
      );
    }
    const relative = path.relative(realWorkspace, realAttachment);
    if (
      relative === ".." ||
      relative.startsWith(`..${path.sep}`) ||
      path.isAbsolute(relative)
    ) {
      if (!selected.sourcePaths.has(projectPathKey(realAttachment))) throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        "agent_handoff_v2 attachment resolves outside the workspace and selected project files",
      );
    }
    if (stats.size !== attachment.size_bytes) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 attachment size changed: ${attachment.resource_id}`,
      );
    }
    let content: Buffer;
    try {
      content = await fs.readFile(realAttachment);
    } catch (error) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 attachment cannot be read: ${stringifyError(error)}`,
      );
    }
    if (content.byteLength !== attachment.size_bytes) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 attachment changed while reading: ${attachment.resource_id}`,
      );
    }
    const actualSha256 = createHash("sha256").update(content).digest("hex");
    if (actualSha256 !== attachment.sha256) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 attachment hash changed: ${attachment.resource_id}`,
      );
    }
    buffers.set(path.normalize(path.resolve(attachment.path)), content);
  }
  return buffers;
}

export async function validateAgentHandoffV2Bundle(
  handoff: AgentHandoffV2,
): Promise<void> {
  const selectedFiles = await loadHandoffProjectFiles(handoff);
  const verifiedAttachments = await readVerifiedAgentHandoffV2Attachments(handoff, selectedFiles);
  const bundleBytes = verifiedAttachments.get(
    path.normalize(path.resolve(handoff.bundle_path)),
  );
  if (!bundleBytes) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 bundle was not verified",
    );
  }
  if (bundleBytes.byteLength > 16 * 1024 * 1024) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 bundle exceeds the bridge limit",
    );
  }
  const raw = bundleBytes.toString("utf8");
  let bundle: any;
  try {
    bundle = JSON.parse(raw);
  } catch (error) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      `agent_handoff_v2 bundle is not valid JSON: ${stringifyError(error)}`,
    );
  }
  const hasExactFields = (value: any, fields: string[]): boolean =>
    Boolean(
      value
      && typeof value === "object"
      && !Array.isArray(value)
      && Object.keys(value).length === fields.length
      && fields.every((field) =>
        Object.prototype.hasOwnProperty.call(value, field)
      ),
    );
  const validateSelectionContextV2 = (
    context: any,
    task: any,
    resources: any[],
  ): void => {
    const fail = (details: string): never => {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 selection context is invalid: ${details}`,
      );
    };
    const boundedString = (
      value: unknown,
      maximumBytes: number,
      required = false,
    ): boolean => (
      typeof value === "string"
      && (!required || value.length > 0)
      && Buffer.byteLength(value, "utf8") <= maximumBytes
    );
    let serialized: string;
    try {
      serialized = JSON.stringify(context);
    } catch {
      fail("cannot serialize");
    }
    if (
      !serialized!
      || Buffer.byteLength(serialized!, "utf8") > 64 * 1024
      || !hasExactFields(context, [
        "$schema",
        "json_role",
        "schema_version",
        "selection_id",
        "project_id",
        "project_epoch",
        "base_generation",
        "staged_not_canonical",
        "coordinate_contract",
        "element",
        "visual_evidence",
        "created_at",
      ])
      || context.$schema !== (
        "https://screph.local/schemas/"
        + "screph-agent-selection-context-3.0.0.schema.json"
      )
      || context.json_role !== "agent_selection_context"
      || context.schema_version !== "3.0.0"
      || !/^[0-9A-HJKMNP-TV-Z]{26}$/.test(
        String(context.selection_id || ""),
      )
      || context.project_id !== task.project_id
      || !Number.isSafeInteger(context.project_epoch)
      || context.project_epoch < 0
      || context.project_epoch > 2147483647
      || context.staged_not_canonical !== true
      || !boundedString(context.created_at, 64, true)
      || Number.isNaN(Date.parse(context.created_at))
    ) {
      fail("identity or envelope");
    }
    if (
      !hasExactFields(context.base_generation, [
        "generation_id",
        "manifest_sha256_bytes",
      ])
      || context.base_generation.generation_id !== task.generation_id
      || context.base_generation.manifest_sha256_bytes
        !== task.manifest_sha256_bytes
    ) {
      fail("base generation correlation");
    }
    const coordinate = context.coordinate_contract;
    if (
      !hasExactFields(coordinate, ["space", "units", "origin"])
      || !["space", "units", "origin"].every(
        (field) => boundedString(coordinate[field], 64, true),
      )
    ) {
      fail("coordinate contract");
    }
    const element = context.element;
    if (!hasExactFields(element, [
      "id",
      "uuid",
      "name",
      "element_type",
      "description_human",
      "geometry",
      "parent_id",
      "children_ids",
    ])) {
      fail("element fields");
    }
    if (
      !boundedString(element.id, 256, true)
      || !boundedString(element.uuid, 128)
      || !boundedString(element.name, 512)
      || !boundedString(element.element_type, 128)
      || !boundedString(element.description_human, 16 * 1024)
      || !boundedString(element.parent_id, 256)
      || !Array.isArray(element.children_ids)
      || element.children_ids.length > 256
      || new Set(element.children_ids).size !== element.children_ids.length
      || !element.children_ids.every(
        (value: unknown) => boundedString(value, 256, true),
      )
    ) {
      fail("element bounds");
    }
    const geometry = element.geometry;
    const polygon = geometry?.type === "polygon";
    const hasPoints = polygon || geometry?.type === "polyline";
    const finiteCoordinate = (v: unknown) => typeof v === "number" && Number.isFinite(v) && Math.abs(v) <= 2147483647;
    if (!hasExactFields(geometry, ["schema_version", "type", "space", "units", "origin", "bbox", "closed", "geometry_revision", "source", ...(hasPoints ? ["points"] : []), ...(polygon ? ["winding"] : [])])
      || geometry.schema_version !== "screph.geometry.v1"
      || !["rect", "ellipse", "polygon", "polyline"].includes(geometry.type)
      || !["space", "units", "origin"].every(key => geometry[key] === coordinate[key])
      || geometry.units !== "px" || geometry.origin !== "top_left"
      || typeof geometry.closed !== "boolean" || (geometry.type !== "polyline" && !geometry.closed)
      || !Number.isSafeInteger(geometry.geometry_revision) || geometry.geometry_revision < 0 || geometry.geometry_revision > 2147483647
      || !hasExactFields(geometry.bbox, ["x", "y", "w", "h"])
      || !Object.values(geometry.bbox).every(finiteCoordinate) || geometry.bbox.w < 0 || geometry.bbox.h < 0
      || !hasExactFields(geometry.source, ["revision", ...(geometry.source?.size_px ? ["size_px"] : [])])
      || !boundedString(geometry.source.revision, 512)) fail("Geometry V1");
    if (geometry.source.size_px && (!hasExactFields(geometry.source.size_px, ["w", "h"])
      || !Object.values(geometry.source.size_px).every(v => Number.isSafeInteger(v) && Number(v) > 0 && Number(v) <= 2147483647))) fail("Geometry source size");
    if (hasPoints) {
      if (!Array.isArray(geometry.points) || geometry.points.length < (polygon ? 3 : 2) || geometry.points.length > 8192
        || !geometry.points.every((p: unknown) => Array.isArray(p) && p.length === 2 && p.every(finiteCoordinate))
        || (polygon && geometry.winding !== "clockwise_screen")) fail("Geometry points");
      const xs = geometry.points.map((p: number[]) => p[0]), ys = geometry.points.map((p: number[]) => p[1]);
      if (Math.abs(Math.min(...xs) - geometry.bbox.x) > 1e-7 || Math.abs(Math.min(...ys) - geometry.bbox.y) > 1e-7
        || Math.abs(Math.max(...xs) - geometry.bbox.x - geometry.bbox.w) > 1e-7
        || Math.abs(Math.max(...ys) - geometry.bbox.y - geometry.bbox.h) > 1e-7) fail("Geometry bounds projection");
    }
    const visual = context.visual_evidence;
    if (
      !hasExactFields(visual, [
        "policy",
        "availability",
        "resource_id",
        "sha256_bytes",
        "size_bytes",
        "reason", "source", "roi_window_px", "mask_encoding",
      ])
      || visual.policy !== "inspect_when_needed"
      || !["attached", "not_available"].includes(visual.availability)
      || !boundedString(visual.reason, 2048)
    ) {
      fail("visual evidence envelope");
    }
    if (visual.mask_encoding !== "alpha_geometry_v1"
      || !hasExactFields(visual.source, ["source_ref", "frame_ref", "source_sha256", "pixel_input"])
      || !["source_ref", "frame_ref", "source_sha256"].every(k => boundedString(visual.source[k], 2048))) fail("Pixel source");
    const pixel = visual.source.pixel_input;
    const pixelStrings = ["layer", "presentation_id", "source_ref", "frame_ref", "material_kind", "pixel_format"];
    const pixelNumbers = ["source_revision", "context_revision", "material_revision"];
    if (!hasExactFields(pixel, []) && (!hasExactFields(pixel, [...pixelStrings, ...pixelNumbers])
      || !pixelStrings.every(k => boundedString(pixel[k], 2048))
      || !pixelNumbers.every(k => Number.isSafeInteger(pixel[k]) && pixel[k] >= 0))) fail("Pixel token");
    if ((visual.availability === "attached" && visual.roi_window_px === null)
      || (visual.roi_window_px !== null && (!Array.isArray(visual.roi_window_px) || visual.roi_window_px.length !== 4
      || !visual.roi_window_px.every((v: number) => Number.isSafeInteger(v) && v >= 0 && v <= 2147483647)
      || visual.roi_window_px[2] <= 0 || visual.roi_window_px[3] <= 0))) fail("Pixel window");
    if (visual.availability === "attached") {
      if (
        !/^res_[0-9a-f]{24}$/.test(String(visual.resource_id || ""))
        || !/^sha256:[0-9a-f]{64}$/.test(
          String(visual.sha256_bytes || ""),
        )
        || !Number.isSafeInteger(visual.size_bytes)
        || visual.size_bytes < 0
        || visual.size_bytes > 8 * 1024 * 1024
      ) {
        fail("attached visual metadata");
      }
      const matching = resources.find(
        (resource) => resource.resource_id === visual.resource_id,
      );
      if (
        !matching
        || matching.semantic_role !== "selection_visual_evidence"
        || matching.sha256_bytes !== visual.sha256_bytes
        || matching.size_bytes !== visual.size_bytes
      ) {
        fail("attached visual resource correlation");
      }
    } else if (
      visual.resource_id !== null
      || visual.sha256_bytes !== null
      || visual.size_bytes !== null
    ) {
      fail("unavailable visual metadata");
    }
  };
  if (!hasExactFields(bundle, [
    "$schema",
    "json_role",
    "schema_version",
    "delivery_id",
    "task_id",
    "task_sha256_bytes",
    "generation_id",
    "manifest_sha256_bytes",
    "adapter_profile",
    "projection_strategy",
    "documents",
    "resources",
    "startup_attachment_refs",
    "visual_evidence_policy",
    "project_file_policy",
    "project_files",
  ]) || !hasExactFields(bundle?.adapter_profile, [
    "id",
    "version",
    "transport_capabilities",
    "agent_environment_capabilities",
    "host_enforced_guarantees",
    "observable_events",
    "maximum_state",
    "write_enforcement",
    "result_observability",
  ]) || !hasExactFields(bundle?.projection_strategy, [
    "id",
    "version",
    "prompt_style",
  ])) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 transport fields are not exact",
    );
  }
  if (
    !bundle ||
    bundle.$schema !== AGENT_HANDOFF_TRANSPORT_DOCUMENT_SCHEMA ||
    bundle.json_role !== "agent_transport_bundle" ||
    bundle.schema_version !== "2.1.0" ||
    bundle.delivery_id !== handoff.delivery_id ||
    bundle.task_id !== handoff.task_id ||
    bundle.task_sha256_bytes !== handoff.task_sha256_bytes ||
    bundle.generation_id !== handoff.generation_id ||
    bundle.manifest_sha256_bytes !== handoff.manifest_sha256_bytes ||
    bundle?.adapter_profile?.id !== handoff.adapter_profile_id ||
    bundle?.adapter_profile?.version !== handoff.adapter_profile_version ||
    bundle?.adapter_profile?.maximum_state !== handoff.maximum_state ||
    bundle?.projection_strategy?.id !== handoff.projection_strategy_id ||
    bundle?.projection_strategy?.version
      !== handoff.projection_strategy_version ||
    bundle.visual_evidence_policy !== "inspect_when_needed"
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 bundle metadata does not match request metadata",
    );
  }
  const removedField = findRemovedRuntimeField(bundle);
  if (removedField) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      `agent_handoff_v2 bundle contains removed runtime field: ${removedField}`,
    );
  }
  const startupRefs = bundle.startup_attachment_refs;
  if (
    !Array.isArray(startupRefs) ||
    !startupRefs.length ||
    startupRefs.some((item: unknown) => typeof item !== "string")
    || new Set(startupRefs).size !== startupRefs.length
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 startup_attachment_refs are invalid",
    );
  }
  const bundleRoot = path.dirname(path.resolve(handoff.bundle_path));
  const expectedAttachmentPaths = new Set<string>();
  for (const rawRef of startupRefs) {
    const ref = String(rawRef);
    if (
      !ref ||
      path.isAbsolute(ref) ||
      ref.split(/[\\/]+/).includes("..")
    ) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        "agent_handoff_v2 contains an unsafe startup attachment ref",
      );
    }
    const resolved = path.normalize(await selectedFiles.resolve(ref));
    expectedAttachmentPaths.add(resolved);
  }
  const actualAttachmentPaths = new Set(
    handoff.attachments.map((item) => path.normalize(path.resolve(item.path))),
  );
  if (
    expectedAttachmentPaths.size !== actualAttachmentPaths.size ||
    [...expectedAttachmentPaths].some(
      (item) => !actualAttachmentPaths.has(item),
    )
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 startup refs do not match request attachments",
    );
  }
  const documents = bundle.documents;
  if (
    !hasExactFields(documents, [
      "task_ref",
      "generation_manifest_ref",
      "agent_index_ref",
      "canonical_ref",
    ]) ||
    documents.task_ref !== "task.json" ||
    documents.generation_manifest_ref !== "generation_manifest.json" ||
    documents.agent_index_ref !== "agent_index.json" ||
    documents.canonical_ref !== (Object.prototype.hasOwnProperty.call(selectedFiles.manifest.project_files.refs, "canonical") ? "sources/canonical" : "canonical.json")
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 document refs are invalid",
    );
  }
  const resources = bundle.resources;
  if (!Array.isArray(resources)) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 resources are invalid",
    );
  }
  const startupResourceRefs = new Set<string>();
  const resourceIds = new Set<string>();
  const resourceRefs = new Map<string, string>();
  for (const resource of resources) {
    if (!hasExactFields(resource, [
      "resource_id",
      "semantic_role",
      "media_type",
      "availability",
      "necessity",
      "path_ref",
      "sha256_bytes",
      "size_bytes",
      ...(resource.source_file === true ? ["source_file"] : []),
      ...(typeof resource.project_ref === "string" && resource.project_ref ? ["project_ref"] : []),
    ])) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        "agent_handoff_v2 resource fields are not exact",
      );
    }
    if (resource.project_ref !== undefined && (path.isAbsolute(resource.project_ref) || /[\\:]/.test(resource.project_ref)
        || resource.project_ref.split("/").some((part: string) => ["", ".", ".."].includes(part)))) {
      throw new BridgeError("failed_invalid_agent_handoff_v2", "Resource project reference is unsafe");
    }
    const ref = String(resource.path_ref || "");
    const expectedDigest = String(resource.sha256_bytes || "");
    const expectedSize = Number(resource.size_bytes);
    const isModel = String(resource.semantic_role || "").startsWith("ml_model_");
    const resourceLimit = CV_DELIVERY_ROLES.has(resource.semantic_role)
      ? MAX_CV_RESOURCE_BYTES : (isModel ? 4096 : 16) * 1024 * 1024;
    if (
      !ref
      || path.isAbsolute(ref)
      || ref.split(/[\\/]+/).includes("..")
      || !/^sha256:[0-9a-f]{64}$/.test(expectedDigest)
      || !Number.isSafeInteger(expectedSize)
      || expectedSize < 0
      || expectedSize > resourceLimit
      || resourceIds.has(String(resource.resource_id))
      || (resourceRefs.has(ref) && resourceRefs.get(ref) !== `${expectedDigest}:${expectedSize}`)
      || !["required", "optional"].includes(String(resource.necessity))
      || !["startup", "on_demand"].includes(
        String(resource.availability || ""),
      )
    ) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        "agent_handoff_v2 resource metadata is invalid",
      );
    }
    if (ref.startsWith("sources/") && ref !== `sources/${resource.resource_id}`) {
      throw new BridgeError("failed_invalid_agent_handoff_v2", "Resource source alias differs from its identity");
    }
    const resourcePath = await selectedFiles.resolve(ref);
    let resourceStats;
    const digest = createHash("sha256");
    let resourceByteCount = 0;
    try {
      resourceStats = await fs.lstat(resourcePath);
      const resourceRealPath = await fs.realpath(resourcePath);
      if (
        resourceStats.isSymbolicLink()
        || !resourceStats.isFile()
        || projectPathKey(resourceRealPath) !== projectPathKey(await selectedFiles.resolve(ref))
      ) {
        throw new Error("resource is not a regular bundle file");
      }
      if (resourceStats.size !== expectedSize) { throw new Error("resource size changed"); }
      const stream = createReadStream(resourceRealPath, { highWaterMark: 1024 * 1024 });
      for await (const chunk of stream) {
        resourceByteCount += chunk.length;
        if (resourceByteCount > expectedSize) { stream.destroy(); throw new Error("resource grew while reading"); }
        digest.update(chunk);
      }
      const after = await fs.lstat(resourcePath);
      if (after.ino !== resourceStats.ino || after.mtimeMs !== resourceStats.mtimeMs || after.size !== resourceStats.size) { throw new Error("resource changed while reading"); }
    } catch (error) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 resource is unavailable: ${stringifyError(error)}`,
      );
    }
    const resourceDigest = `sha256:${
      digest.digest("hex")
    }`;
    if (
      resourceStats.size !== expectedSize
      || resourceByteCount !== expectedSize
      || resourceDigest !== expectedDigest
    ) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        "agent_handoff_v2 resource hash or size changed",
      );
    }
    if (resource.availability === "startup") {
      startupResourceRefs.add(ref);
    }
    resourceIds.add(String(resource.resource_id));
    resourceRefs.set(ref, `${expectedDigest}:${expectedSize}`);
  }
  const simplifiedDocuments =
    bundle.projection_strategy.id === "simplified_documents";
  const requiredDocumentRefs = simplifiedDocuments
    ? ["task.json", "transport.json"]
    : [
      "task.json",
      "transport.json",
      "generation_manifest.json",
      "agent_index.json",
      documents.canonical_ref,
    ];
  const requiredStartupRefs = new Set([
    ...requiredDocumentRefs,
    ...startupResourceRefs,
  ]);
  if (
    requiredStartupRefs.size !== startupRefs.length
    || startupRefs.some((ref: string) => !requiredStartupRefs.has(ref))
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 startup refs do not match required documents/resources",
    );
  }
  if (simplifiedDocuments) {
    const projections = resources.filter(
      (resource: any) =>
        resource.semantic_role === "agent_document_projection"
        && resource.availability === "startup"
        && resource.necessity === "required"
        && resource.media_type === "application/json",
    );
    if (projections.length !== 1) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        "simplified handoff requires one startup agent document projection",
      );
    }
  }
  const attachmentJson = (ref: string, label: string): any => {
    const content = verifiedAttachments.get(
      path.normalize(path.resolve(bundleRoot, ref)),
    );
    if (!content) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 ${label} attachment is absent`,
      );
    }
    try {
      return JSON.parse(content.toString("utf8"));
    } catch (error) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 ${label} is invalid JSON: ${stringifyError(error)}`,
      );
    }
  };
  const bundleFile = async (
    ref: string,
    label: string,
    maximumBytes = 16 * 1024 * 1024,
  ): Promise<Buffer> => {
    if (
      !ref
      || path.isAbsolute(ref)
      || ref.split(/[\\/]+/).includes("..")
    ) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 ${label} ref is unsafe`,
      );
    }
    const candidate = await selectedFiles.resolve(ref);
    try {
      const stats = await fs.lstat(candidate);
      const realCandidate = await fs.realpath(candidate);
      const selectedCandidate = await selectedFiles.resolve(ref);
      if (
        stats.isSymbolicLink()
        || !stats.isFile()
        || stats.size > maximumBytes
        || projectPathKey(selectedCandidate) !== projectPathKey(realCandidate)
      ) {
        throw new Error("document is not a bounded regular bundle file");
      }
      const content = await fs.readFile(realCandidate);
      if (content.byteLength !== stats.size) {
        throw new Error("document changed while reading");
      }
      return content;
    } catch (error) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 ${label} is unavailable: ${stringifyError(error)}`,
      );
    }
  };
  const parseBundleJson = (content: Buffer, label: string): any => {
    try {
      return JSON.parse(content.toString("utf8"));
    } catch (error) {
      throw new BridgeError(
        "failed_invalid_agent_handoff_v2",
        `agent_handoff_v2 ${label} is invalid JSON: ${stringifyError(error)}`,
      );
    }
  };
  const taskPath = path.normalize(
    path.resolve(bundleRoot, documents.task_ref),
  );
  const taskBytes = verifiedAttachments.get(taskPath);
  if (
    !taskBytes
    || `sha256:${
      createHash("sha256").update(taskBytes).digest("hex")
    }` !== handoff.task_sha256_bytes
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 task hash changed",
    );
  }
  const task = attachmentJson(documents.task_ref, "task");
  if (!hasExactFields(task, [
    "$schema",
    "json_role",
    "schema_version",
    "task_id",
    "project_id",
    "generation_id",
    "manifest_sha256_bytes",
    "objective",
    "target",
    "write_policy",
    "verification",
    "capabilities",
    "task_context",
    "live_editor_context",
    "created_at",
  ]) ||
    task.json_role !== "agent_task"
    || task.schema_version !== "3.0.0"
    || task.task_id !== handoff.task_id
    || task.generation_id !== handoff.generation_id
    || task.manifest_sha256_bytes !== handoff.manifest_sha256_bytes
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 task identity is invalid",
    );
  }
  if (task.task_context !== null) {
    validateSelectionContextV2(task.task_context, task, resources);
  }
  const manifestRef = documents.generation_manifest_ref;
  const manifestBytes = await bundleFile(
    manifestRef,
    "generation manifest",
  );
  const manifest = parseBundleJson(manifestBytes, "generation manifest");
  if (
    !manifestBytes
    || `sha256:${
      createHash("sha256").update(manifestBytes).digest("hex")
    }` !== handoff.manifest_sha256_bytes
    || !hasExactFields(manifest, [
      "$schema",
      "json_role",
      "schema_version",
      "generation_id",
      "project_id",
      "created_at",
      "producer",
      "canonical",
      "agent_index",
      "resources",
      "validation",
      "project_files",
    ])
    || manifest.json_role !== "agent_generation"
    || manifest.schema_version !== AGENT_HANDOFF_SCHEMA_VERSION
    || manifest.generation_id !== handoff.generation_id
    || manifest.project_id !== task.project_id
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 generation identity is invalid",
    );
  }
  const projectPaths = new Set<string>([projectPathKey(await selectedFiles.resolve(documents.canonical_ref))]);
  for (const resource of resources) {
    const frozen = manifest.resources.find((item: any) => item.resource_id === resource.resource_id);
    const copied = !resource.path_ref.startsWith("sources/");
    const immutableModelSource = resource.semantic_role.startsWith("ml_model_") && !copied;
    if (!immutableModelSource && (frozen?.project_ref || (frozen?.semantic_role === "authoring_guide" && copied)
        || (resource.source_file === true && (resource.project_ref || copied)))) {
      projectPaths.add(projectPathKey(await selectedFiles.resolve(resource.path_ref)));
    }
  }
  const granted = task.write_policy?.project_files;
  if (!Array.isArray(granted) || granted.some((file: any) => typeof file !== "string" || !path.isAbsolute(file))
      || new Set(granted.map(projectPathKey)).size !== granted.length || granted.length !== projectPaths.size
      || granted.some((file: string) => !projectPaths.has(projectPathKey(file)))) {
    throw new BridgeError("failed_invalid_agent_handoff_v2", "Task project file authority differs from selected files");
  }
  const readOnlyPaths = new Set([...selectedFiles.sourcePaths].filter(file => !projectPaths.has(file)));
  const readOnlyGrant = task.write_policy?.read_files ?? [];
  if (!Array.isArray(readOnlyGrant) || readOnlyGrant.some((file: any) => typeof file !== "string" || !path.isAbsolute(file))
      || new Set(readOnlyGrant.map(projectPathKey)).size !== readOnlyGrant.length || readOnlyGrant.length !== readOnlyPaths.size
      || readOnlyGrant.some((file: string) => !readOnlyPaths.has(projectPathKey(file)))) {
    throw new BridgeError("failed_invalid_agent_handoff_v2", "Task read-only file authority differs from selected sources");
  }
  const canonicalBytes = await bundleFile(
    documents.canonical_ref,
    "canonical project",
    32 * 1024 * 1024,
  );
  const indexBytes = await bundleFile(
    documents.agent_index_ref,
    "agent index",
    32 * 1024 * 1024,
  );
  const readableSources = new Map<string, [string, number]>([
    ["task.json", ["task.json", 4 * 1024 * 1024]],
    ["canonical.json", ["canonical.json", 32 * 1024 * 1024]],
    ["agent_index.json", ["agent_index.json", 32 * 1024 * 1024]],
    ["generation_manifest.json", ["generation_manifest.json", 4 * 1024 * 1024]],
  ]);
  if (documents.canonical_ref.startsWith("sources/")) { readableSources.delete("canonical.json"); }
  for (const resource of resources) {
    if (resource.path_ref.startsWith("sources/")) { continue; }
    const media = String(resource.media_type).split(";", 1)[0].trim().toLowerCase();
    if (resource.semantic_role !== "human_readable_document" && (media === "application/json" || media.endsWith("+json"))) {
      readableSources.set(resource.path_ref, [resource.semantic_role, 16 * 1024 * 1024]);
    }
  }
  const readable = resources.filter((item: any) => item.semantic_role === "human_readable_document");
  if (readable.length !== readableSources.size) {
    throw new BridgeError("failed_invalid_agent_handoff_v2", "Readable document set differs from JSON sources; reprepare the bundle");
  }
  for (const [sourceRef, [title, limit]] of readableSources) {
    const source = await bundleFile(sourceRef, "readable JSON source", limit);
    const expected = renderJsonMarkdown(source, sourceRef, title);
    const availability = "on_demand";
    const id = readableResourceId(expected, sourceRef, availability);
    const actual = readable.find((item: any) => item.resource_id === id);
    if (!actual || actual.path_ref !== `resources/${id}.md` || actual.media_type !== "text/markdown" || actual.necessity !== "optional" || actual.availability !== availability || actual.size_bytes !== expected.length || actual.sha256_bytes !== `sha256:${createHash("sha256").update(expected).digest("hex")}`) {
      throw new BridgeError("failed_invalid_agent_handoff_v2", "Readable document differs from its JSON source; reprepare the bundle");
    }
  }
  if (
    !canonicalBytes
    || !indexBytes
    || `sha256:${
      createHash("sha256").update(canonicalBytes).digest("hex")
    }` !== manifest?.canonical?.sha256_bytes
    || `sha256:${
      createHash("sha256").update(indexBytes).digest("hex")
    }` !== manifest?.agent_index?.sha256_bytes
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 canonical or index digest is invalid",
    );
  }
  const agentIndex = parseBundleJson(indexBytes, "agent index");
  try {
    const cvIndex = resources.find((item: any) => item.semantic_role === CV_INDEX_ROLE);
    const cvIndexBytes = cvIndex ? await bundleFile(cvIndex.path_ref, "CV delivery index") : undefined;
    validateFrozenCvDelivery(canonicalBytes, manifest.resources, resources, cvIndexBytes);
  } catch (error) {
    throw new BridgeError("failed_invalid_agent_handoff_v2", stringifyError(error));
  }
  if (
    agentIndex?.json_role !== "agent_index"
    || agentIndex?.schema_version !== "2.1.0"
    || agentIndex?.authoring_hints?.canonical_source !== documents.canonical_ref
    || agentIndex?.project_id !== task.project_id
    || agentIndex?.canonical_sha256_bytes
      !== manifest.canonical.sha256_bytes
  ) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "agent_handoff_v2 agent index identity is invalid",
    );
  }
}

function findRemovedRuntimeField(value: unknown, prefix = ""): string {
  const removed = new Set([
    "voice_annotation_text",
    "main_annotation",
    "legacy_runs",
  ]);
  if (Array.isArray(value)) {
    for (let index = 0; index < value.length; index += 1) {
      const found = findRemovedRuntimeField(value[index], `${prefix}[${index}]`);
      if (found) {
        return found;
      }
    }
    return "";
  }
  if (!value || typeof value !== "object") {
    return "";
  }
  for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
    const location = prefix ? `${prefix}.${key}` : key;
    if (removed.has(key)) {
      return location;
    }
    const found = findRemovedRuntimeField(child, location);
    if (found) {
      return found;
    }
  }
  return "";
}

function preparedAgentHandoffV2(
  handoff: AgentHandoffV2 | null,
): AgentHandoffV2 | null {
  return handoff
    ? { ...handoff, delivery_state: "prepared_for_user" }
    : handoff;
}

async function verifyAgentHandoffV2AttachmentImmediatelyBeforeUse(
  filePath: string,
  experiment: AgentHandoffV2,
): Promise<void> {
  const normalizedPath = path.normalize(path.resolve(filePath));
  const attachment = experiment.attachments.find(
    (item) => item.path === normalizedPath,
  );
  if (!attachment) {
    throw new BridgeError(
      "failed_invalid_agent_handoff_v2",
      "attachment is not present in the handoff manifest",
    );
  }
  await readVerifiedAgentHandoffV2Attachments({
    ...experiment,
    attachments: [attachment],
  });
}

async function verifyGenericAttachmentImmediatelyBeforeUse(
  filePath: string,
  workspace: string,
  manifest: AttachmentManifestEntry[],
  handoff: AgentHandoffV2 | null = null,
): Promise<void> {
  const key = requestKey(filePath);
  const entry = manifest.find((item) => requestKey(item.path) === key);
  if (!entry) {
    throw new BridgeError(
      "failed_invalid_attachment_manifest",
      `attachment is missing from the generic manifest: ${filePath}`,
    );
  }
  await validateAttachmentManifestBeforeComposer(workspace, [entry], handoff);
}

async function attachFilesToThread(
  attachments: string[],
  snapshot: CommandSnapshot,
  context: ScrephLogContext | null,
  agentHandoffV2: AgentHandoffV2 | null,
  workspace: string,
  attachmentManifest: AttachmentManifestEntry[],
): Promise<number> {
  if (!attachments.length) {
    return 0;
  }

  await logBridge(context, "info", "Checking the files to attach in Codex", {
    count: attachments.length,
    attachments,
  });
  const uris = attachments.map((attachment) => vscode.Uri.file(attachment));

  if (hasCommand(snapshot, CODEX_ADD_FILE_COMMAND)) {
    let attachedCount = 0;
    for (let index = 0; index < uris.length; index += 1) {
      const attachment = attachments[index];
      try {
        await logBridge(context, "info", "Attaching a file in Codex", {
          command: CODEX_ADD_FILE_COMMAND,
          attachment,
        });
        await executeCodexCommandWithRetry(
          CODEX_ADD_FILE_COMMAND,
          [uris[index]],
          "Attaching a file in Codex",
          context,
          {
            beforeAttempt: async () => {
              await verifyGenericAttachmentImmediatelyBeforeUse(
                attachment,
                workspace,
                attachmentManifest,
                agentHandoffV2,
              );
              if (agentHandoffV2) {
                await verifyAgentHandoffV2AttachmentImmediatelyBeforeUse(
                  attachment,
                  agentHandoffV2,
                );
              }
            },
          },
        );
        attachedCount += 1;
        await logBridge(context, "info", "The file is attached in Codex", {
          command: CODEX_ADD_FILE_COMMAND,
          attachment,
        });
      } catch (error) {
        if (error instanceof BridgeError) {
          throw error;
        }
        throw new BridgeError(
          "failed_attach_file_command",
          `${CODEX_ADD_FILE_COMMAND} failed for ${attachment}: ${stringifyError(error)}`,
        );
      }
    }
    return attachedCount;
  }

  if (hasCommand(snapshot, CODEX_ADD_FILES_COMMAND)) {
    try {
      await logBridge(context, "warning", "Attaching files in Codex through an undocumented fallback", {
        command: CODEX_ADD_FILES_COMMAND,
        count: attachments.length,
      });
      await executeCodexCommandWithRetry(
        CODEX_ADD_FILES_COMMAND,
        [uris],
        "Attaching files in Codex",
        context,
        {
          beforeAttempt: async () => {
            for (const attachment of attachments) {
              await verifyGenericAttachmentImmediatelyBeforeUse(
                attachment,
                workspace,
                attachmentManifest,
              );
              if (agentHandoffV2) {
                await verifyAgentHandoffV2AttachmentImmediatelyBeforeUse(
                  attachment,
                  agentHandoffV2,
                );
              }
            }
          },
        },
      );
      await logBridge(context, "info", "The files are attached in Codex", {
        command: CODEX_ADD_FILES_COMMAND,
        count: attachments.length,
      });
      return attachments.length;
    } catch (error) {
      if (error instanceof BridgeError) {
        throw error;
      }
      throw new BridgeError(
        "failed_attach_files_command",
        `${CODEX_ADD_FILES_COMMAND} failed: ${stringifyError(error)}`,
      );
    }
  }

  throw new BridgeError(
    "failed_missing_codex_file_command",
    `Commands ${CODEX_ADD_FILE_COMMAND}/${CODEX_ADD_FILES_COMMAND} are not available. Install or enable the OpenAI Codex extension.`,
  );
}

async function copyComposerMessageForUser(
  composerMessage: string,
  context: ScrephLogContext | null,
): Promise<void> {
  const text = String(composerMessage || "").trim();
  if (!text) {
    throw new BridgeError(
      "rejected_empty_message",
      "composer_message is empty",
    );
  }

  try {
    await vscode.env.clipboard.writeText(text);
    await logBridge(context, "info", "The prompt is copied for explicit pasting", {
      composerChars: text.length,
      method: "vscode.env.clipboard.writeText",
    });
    void vscode.window.showInformationMessage(
      "Screph attached the task files and copied the prompt. "
      + "Paste it into Codex, review it, then press Send.",
    );
  } catch (error) {
    throw new BridgeError(
      "failed_copy_prompt",
      `Failed to copy the prompt for explicit pasting: ${stringifyError(error)}`,
    );
  }
}

async function prepareCodexComposer(
  message: string,
  composerMessage: string,
  attachments: string[],
  context: ScrephLogContext | null,
  readiness: ReadinessOptions,
  agentHandoffV2: AgentHandoffV2 | null,
  workspace: string,
  attachmentManifest: AttachmentManifestEntry[],
): Promise<SubmitResult> {
  if (!message.trim()) {
    throw new BridgeError("rejected_empty_message", "message is empty");
  }

  await logBridge(context, "info", "Sending the request to Codex has started", {
    messageChars: message.length,
    attachments: attachments.length,
    readiness: readinessOptionsForLog(readiness),
  });
  const snapshot = await waitForCodexCommandSurface(context);
  await logCommandAvailability(context, snapshot);

  if (!attachments.length) {
    throw new BridgeError(
      "failed_no_codex_attachments",
      "The Screph request has no files to add to Codex. Check payload_path/attachments in the request JSON.",
    );
  }

  try {
    await openCodexSidebarWithRetry(
      "Opening the Codex sidebar before passing the context",
      context,
      CODEX_OPEN_SIDEBAR_TOTAL_TIMEOUT_MS,
    );
  } catch (error) {
    throw new BridgeError(
      "failed_open_codex_sidebar",
      `Command ${CODEX_OPEN_SIDEBAR_COMMAND} did not open Codex: ${stringifyError(error)}`,
    );
  }
  const readinessDetails = await waitForCodexReadiness(
    readiness,
    snapshot,
    context,
  );

  // Command discovery, sidebar activation and the configured pause can take
  // minutes. Recheck every generic attachment after those waits and again in
  // each command attempt immediately before the add-file call.
  await validateAttachmentManifestBeforeComposer(
    workspace,
    attachmentManifest,
    agentHandoffV2,
  );
  if (agentHandoffV2) {
    // Readiness may include a long user-visible delay.  Re-check after it,
    // then each attachment is checked once more immediately before the Codex
    // add-file command.
    await validateAgentHandoffV2Bundle(agentHandoffV2);
  }
  const attachedCount = await attachFilesToThread(
    attachments,
    snapshot,
    context,
    agentHandoffV2,
    workspace,
    attachmentManifest,
  );

  if (attachedCount <= 0) {
    throw new BridgeError(
      "failed_no_codex_attachments",
      "The Screph request has no files to add to Codex. Check payload_path/attachments in the request JSON.",
    );
  }

  try {
    await openCodexSidebarWithRetry(
      "Focusing the Codex sidebar after passing the context",
      context,
      CODEX_FOCUS_SIDEBAR_TOTAL_TIMEOUT_MS,
    );
    await delay(CODEX_POST_ATTACH_SETTLE_MS);
    await requireOpenWorkspace(await fs.realpath(workspace));
    await copyComposerMessageForUser(composerMessage, context);
  } catch (error) {
    throw new BridgeError(
      "failed_copy_prompt",
      `Failed to prepare the prompt after attaching: ${stringifyError(error)}`,
    );
  }

  await logBridge(context, "info", "The context is passed through the Codex commands", {
    attachedCount,
    prompt: "copied_for_explicit_user_paste",
    composerChars: composerMessage.trim().length,
    composerInsertMethod: "explicit_clipboard_paste",
    strategy: `openSidebar_${readiness.strategy}_addFileToThread_copyPrompt`,
    readinessDetails,
    webviewReady: readinessDetails,
  });
  return {
    status: "context_attached_prompt_copied_for_user",
    attachedCount,
    details: `Codex attachment command(s) completed for ${attachedCount} file(s); prompt copied for explicit user paste; readiness=${readinessDetails}.`,
  };
}

function formatCountdownSeconds(milliseconds: number): string {
  return (Math.max(0, milliseconds) / 1000).toFixed(1);
}

function fixedDelayCountdownRemainingMs(): number {
  if (!fixedDelayCountdownStatus) {
    return 0;
  }
  return Math.max(0, fixedDelayCountdownStatus.deadlineMs - Date.now());
}

function startFixedDelayStatusCountdown(
  status: FixedDelayCountdownStatus,
): void {
  stopFixedDelayStatusCountdown();
  fixedDelayCountdownStatus = status;
  fixedDelayCountdownTimer = setInterval(updatePendingStatusBar, 250);
  updatePendingStatusBar();
}

function stopFixedDelayStatusCountdown(): void {
  if (fixedDelayCountdownTimer) {
    clearInterval(fixedDelayCountdownTimer);
    fixedDelayCountdownTimer = null;
  }
  fixedDelayCountdownStatus = null;
  updatePendingStatusBar();
}

async function delayWithStatusCountdown(
  milliseconds: number,
  context: ScrephLogContext | null,
  options: ReadinessOptions,
): Promise<void> {
  const delayMs = Math.max(0, Math.floor(milliseconds));
  if (delayMs <= 0) {
    return;
  }
  startFixedDelayStatusCountdown({
    requestId: context?.requestId || "unknown",
    trigger: "fixed_delay",
    deadlineMs: Date.now() + delayMs,
    totalMs: delayMs,
    timerSource: options.fixedDelayTimerSource || "bridge_extension_window_timer",
  });
  try {
    await delay(delayMs);
  } finally {
    stopFixedDelayStatusCountdown();
  }
}

function requestStatusIdentity(request: PendingRequest): string[] {
  const workspaceName = path.basename(path.normalize(request.workspace)) || "workspace";
  return [
    `request=${request.requestId || "unknown"}`,
    `kind=${request.kind}`,
    ...(request.projectLabel ? [`project=${request.projectLabel}`] : []),
    `workspace=${workspaceName}`,
    `attachments=${request.attachments.length}`,
    `attempt=${request.attempts}`,
  ];
}

function requestKindLabel(kind: string): string {
  switch (String(kind || "").trim().toLowerCase()) {
    case "generate_code":
      return "Generate/update code";
    case "selection_json":
    case "selection_text":
      return "Selected element";
    case "tree_module_agent_task":
      return "Tree module";
    default:
      return "Screph task";
  }
}

function updatePendingStatusBar(): void {
  if (!pendingStatusItem) {
    return;
  }

  if (fixedDelayCountdownStatus) {
    const remainingMs = fixedDelayCountdownRemainingMs();
    pendingStatusItem.text = (
      `$(watch) Screph: preparation pause ${formatCountdownSeconds(remainingMs)}s`
    );
    pendingStatusItem.tooltip = [
      "Pause before attaching files for Codex; no model turn is running.",
      `request=${fixedDelayCountdownStatus.requestId}`,
      `remaining_ms=${remainingMs}`,
      `total_ms=${fixedDelayCountdownStatus.totalMs}`,
      `timer_source=${fixedDelayCountdownStatus.timerSource}`,
    ].join("\n");
    pendingStatusItem.show();
    return;
  }

  if (sendingKey) {
    const sending = pendingRequests.get(sendingKey);
    pendingStatusItem.text = "$(sync~spin) Screph: preparing in Codex";
    pendingStatusItem.tooltip = [
      "Screph Bridge is attaching files and copying prompt text; the model is not running.",
      ...(sending ? requestStatusIdentity(sending) : []),
    ].join("\n");
    pendingStatusItem.show();
    return;
  }

  const count = pendingRequests.size;
  if (count <= 0) {
    pendingStatusItem.hide();
    return;
  }

  const selected = getNewestPendingRequest();
  if (!selected) {
    pendingStatusItem.hide();
    return;
  }
  const failed = Boolean(selected.lastError);
  const markerPending = Boolean(selected.pendingFinalEvent);
  pendingStatusItem.text = (
    `${
      markerPending
        ? "$(save) Screph: context prepared; save status"
        : failed
          ? "$(warning) Screph: preparation failed"
          : "$(comment-discussion) Screph: task ready"
    }`
    + (count > 1 ? ` (+${count - 1})` : "")
  );
  pendingStatusItem.tooltip = [
    markerPending
      ? "Files are attached and the prompt is copied. Click to retry only the durable status marker."
      : failed
      ? "Click to retry preparation in this VS Code session."
      : count > 1
        ? "Multiple tasks are queued. Click to choose the task to prepare."
        : "Queued locally. Click to attach files and copy the prompt for explicit paste.",
    "Paste the copied prompt into Codex, review it, then press Send.",
    ...requestStatusIdentity(selected),
    `queued_requests=${count}`,
    ...(selected.lastError ? [`last_error=${selected.lastError}`] : []),
  ].join("\n");
  pendingStatusItem.show();
}

function createPendingStatusBar(context: vscode.ExtensionContext): void {
  pendingStatusItem = vscode.window.createStatusBarItem(
    "screph.codex.pending",
    vscode.StatusBarAlignment.Left,
    100,
  );
  pendingStatusItem.name = "Screph Codex Pending Task";
  pendingStatusItem.command = "screph.codex.preparePendingForUser";
  context.subscriptions.push(pendingStatusItem);
  updatePendingStatusBar();
}

function rememberPendingRequest(request: PendingRequest): void {
  const existing = pendingRequests.get(request.key);
  pendingRequests.set(request.key, {
    ...request,
    attempts: existing?.attempts ?? request.attempts,
    lastError: existing?.lastError,
    pendingFinalEvent: existing?.pendingFinalEvent ?? request.pendingFinalEvent,
  });
  updatePendingStatusBar();
}

function pendingStatusDetails(): string {
  return (
    "Queued locally. Open Codex and run "
    + "'Screph: Prepare Next or Retry Task in Codex' to attach files and copy "
    + "the prompt. Paste it into Codex, review it, then press Send."
  );
}

async function parseRequest(filePath: string): Promise<any | null> {
  let bytes: Buffer;
  try {
    const pathStats = await fs.lstat(filePath);
    if (pathStats.isSymbolicLink() || !pathStats.isFile()) {
      throw new BridgeError(
        "failed_read_request",
        "request must be a regular non-symlink file",
      );
    }
    if (pathStats.size > MAX_REQUEST_BYTES) {
      throw new BridgeError(
        "failed_request_too_large",
        `request exceeds ${MAX_REQUEST_BYTES} bytes`,
      );
    }
    const handle = await fs.open(filePath, "r");
    const buffer = Buffer.allocUnsafe(pathStats.size);
    let totalBytes = 0;
    let grewWhileReading = false;
    try {
      while (totalBytes < buffer.byteLength) {
        const result = await handle.read(
          buffer,
          totalBytes,
          buffer.byteLength - totalBytes,
          null,
        );
        if (result.bytesRead === 0) {
          break;
        }
        totalBytes += result.bytesRead;
      }
      const extraByte = Buffer.allocUnsafe(1);
      const extraResult = await handle.read(extraByte, 0, 1, null);
      grewWhileReading = extraResult.bytesRead > 0;
    } finally {
      await handle.close();
    }
    if (grewWhileReading) {
      throw new BridgeError(
        "failed_request_too_large",
        "request changed or grew while reading",
      );
    }
    bytes = buffer.subarray(0, totalBytes);
  } catch (error) {
    if (error instanceof BridgeError) {
      throw error;
    }
    const details = `Failed to read the file ${filePath}: ${stringifyError(error)}`;
    output.appendLine(details);
    await writeBridgeEvent(filePath, "", "failed_read_request", details);
    return null;
  }
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes));
  } catch {
    // JSON.parse errors may include the request text. Keep prompts and project
    // contents out of diagnostic channels and never repair invalid UTF-8.
    const details = `Invalid UTF-8 or JSON request: ${filePath}`;
    output.appendLine(details);
    await writeBridgeEvent(filePath, "", "failed_invalid_json", details);
    return null;
  }
}

async function queueRequest(
  filePath: string,
  source: QueueSource,
): Promise<void> {
  const key = requestKey(filePath);
  if (processed.has(key) || (cancelled.has(key) && !inFlight.has(key))) {
    return;
  }
  if (inFlight.has(key)) {
    output.appendLine(`Skipping a request that is already being processed: ${filePath}`);
    return;
  }

  inFlight.add(key);
  let requestId = "";
  let requestKind = "";
  let requestAttachmentCount = 0;
  let logContext: ScrephLogContext | null = null;
  try {
    const data = await parseRequest(filePath);
    if (!data) {
      return;
    }

    const kind = normalizeKind(data?.kind);
    requestKind = kind || "unknown";
    requestId = String(data?.id || "").trim();
    logContext = createScrephLogContext(data, filePath, requestId, kind);
    if (!SAFE_REQUEST_ID.test(requestId)) {
      throw new BridgeError(
        "failed_invalid_request_id",
        "request.id must be a filename-safe opaque identifier",
      );
    }
    if (cancelled.has(key)) {
      const cancelledMarkerWritten = await writeBridgeEvent(
        filePath,
        requestId,
        "cancelled_user",
        "Request was dismissed while it was being validated.",
        null,
      );
      if (!cancelledMarkerWritten) {
        forgetCancelled(key);
        void vscode.window.showErrorMessage(
          "Screph Codex Bridge: the cancellation could not be saved; "
          + "the task stays in the queue.",
        );
      } else {
        markProcessed(key);
        return;
      }
    }
    const workspace = String(data?.workspace || "").trim();
    const readiness = resolveFixedDelayAgainstBridgeWindowTimer(
      getRequestReadinessOptions(data),
    );
    const markerStatus = await readBridgeStatus(filePath, requestId);
    if (isFinalBridgeStatus(markerStatus)) {
      markProcessed(key);
      await logBridge(logContext, "info", "Skipping an already processed request", {
        requestId: requestId || "unknown",
        path: filePath,
        markerStatus,
      });
      return;
    }
    if (
      !pendingRequests.has(key)
      && pendingRequests.size >= MAX_PENDING_REQUESTS
    ) {
      throw new BridgeError(
        "failed_pending_queue_full",
        (
          "pending request queue is full; dismiss or prepare existing "
          + `requests first (limit=${MAX_PENDING_REQUESTS})`
        ),
      );
    }
    const message = String(data?.message || "").trim();
    const composerMessage = String(data?.composer_message || message).trim();
    const attachments = normalizeAttachments(data);
    const attachmentManifest = normalizeAttachmentManifest(data, attachments);
    const projectJsonPath = String(data?.project_json || "").trim();
    const projectLabel = (
      normalizeProjectLabel(data?.project_label)
      || normalizeProjectLabel(projectJsonPath)
    );
    requestAttachmentCount = attachments.length;
    const agentHandoffV2 = normalizeAgentHandoffV2(
      data,
      requestId,
      workspace,
      attachments,
      attachmentManifest,
      filePath,
    );
    await validateRequestWorkspaceAndAttachments(filePath, workspace, attachments, agentHandoffV2);
    if (agentHandoffV2) {
      await validateAgentHandoffV2Bundle(agentHandoffV2);
    }
    if (!message || !composerMessage) {
      const details = "message is empty";
      await writeBridgeEvent(
        filePath,
        requestId,
        "rejected_empty_message",
        details,
        null,
        {
          kind: requestKind,
          attempt: 0,
          attachmentCount: requestAttachmentCount,
        },
      );
      markProcessed(key);
      await logBridge(logContext, "error", "The Codex request is rejected: empty message");
      void vscode.window.showWarningMessage(`Screph Codex Bridge: ${details}`);
      return;
    }
    const latestMarkerStatus = await readBridgeStatus(filePath, requestId);
    if (isFinalBridgeStatus(latestMarkerStatus)) {
      markProcessed(key);
      await logBridge(
        logContext,
        "info",
        "Skipping a request that finished during validation",
        { requestId, markerStatus: latestMarkerStatus },
      );
      return;
    }
    if (cancelled.has(key)) {
      const cancelledMarkerWritten = await writeBridgeEvent(
        filePath,
        requestId,
        "cancelled_user",
        "Request was dismissed while it was being validated.",
        null,
      );
      if (!cancelledMarkerWritten) {
        forgetCancelled(key);
        void vscode.window.showErrorMessage(
          "Screph Codex Bridge: the cancellation could not be saved; "
          + "the task stays in the queue.",
        );
      } else {
        markProcessed(key);
        return;
      }
    }

    const request: PendingRequest = {
      key,
      filePath,
      requestId,
      kind: kind || "unknown",
      projectLabel,
      workspace,
      message,
      composerMessage,
      attachments,
      attachmentManifest,
      screphLogEndpoint: String(data?.screph_log_endpoint || "").trim(),
      queuedAt: Date.now(),
      attempts: 0,
      readiness,
      agentHandoffV2,
    };
    rememberPendingRequest(request);

    const shouldRewritePendingMarker =
      !isPendingBridgeStatus(markerStatus) || markerStatus === "sending_to_codex";
    if (shouldRewritePendingMarker) {
      await writeBridgeEvent(
        filePath,
        requestId,
        "pending_user_send",
        pendingStatusDetails(),
        agentHandoffV2,
        pendingEventMetadata(request),
      );
    }

    await logBridge(logContext, "info", "The Codex request is queued", {
      requestId: requestId || "unknown",
      kind: kind || "unknown",
      attachments: attachments.length,
      workspace: request.workspace,
      bridgeVersion: BRIDGE_EXTENSION_VERSION,
      source,
      markerStatus: markerStatus || "none",
      readiness: readinessOptionsForLog(readiness),
    });

  } catch (error) {
    const status =
      error instanceof BridgeError ? error.status : "failed_unexpected_bridge_error";
    const details = stringifyError(error);
    await logBridge(logContext, "error", "Failed to queue the Codex request", {
      status,
      details,
    });
    await writeBridgeEvent(
      filePath,
      requestId,
      status,
      details,
      null,
      {
        kind: requestKind,
        attempt: 0,
        attachmentCount: requestAttachmentCount,
      },
    );
    markProcessed(key);
    void vscode.window.showErrorMessage(
      userFacingBridgeFailure(status, details, { retryable: false }),
    );
  } finally {
    inFlight.delete(key);
  }
}

function getNewestPendingRequest(): PendingRequest | null {
  const requests = Array.from(pendingRequests.values());
  const failed = requests
    .filter((request) => Boolean(request.lastError))
    .sort((left, right) => right.queuedAt - left.queuedAt);
  if (failed.length) {
    return failed[0];
  }
  requests.sort((left, right) => right.queuedAt - left.queuedAt);
  return requests.length ? requests[0] : null;
}

async function prepareOnePendingRequest(
  request: PendingRequest,
  trigger: string,
): Promise<void> {
  if (sendingKey) {
    void vscode.window.showWarningMessage(
      "Screph Codex Bridge: another Codex send is already running.",
    );
    return;
  }

  sendingKey = request.key;
  request.attempts += 1;
  request.readiness = resolveFixedDelayAgainstBridgeWindowTimer(request.readiness);
  updatePendingStatusBar();

  const logContext = createScrephLogContextFromPending(request);
  if (request.pendingFinalEvent) {
    try {
      const pendingFinalEvent = request.pendingFinalEvent;
      const finalMarkerWritten = await writeBridgeEvent(
        request.filePath,
        request.requestId,
        pendingFinalEvent.status,
        pendingFinalEvent.details,
        pendingFinalEvent.agentHandoffV2,
        pendingEventMetadata(request),
      );
      if (!finalMarkerWritten) {
        request.lastError =
          "The files are attached and the prompt is copied, but the final marker was not saved again.";
        void vscode.window.showErrorMessage(
          "Screph Codex Bridge: the files are already attached and the prompt is copied; "
          + "only the final status could not be saved.",
        );
        return;
      }
      request.pendingFinalEvent = undefined;
      request.lastError = undefined;
      pendingRequests.delete(request.key);
      markProcessed(request.key);
      await logBridge(logContext, "info", "The final marker is saved after a retry", {
        status: pendingFinalEvent.status,
        attempts: request.attempts,
      });
    } finally {
      sendingKey = null;
      updatePendingStatusBar();
    }
    return;
  }
  try {
    await writeBridgeEvent(
      request.filePath,
      request.requestId,
      "sending_to_codex",
      `Preparing pending Screph context in Codex. trigger=${trigger}`,
      request.agentHandoffV2,
      pendingEventMetadata(request),
    );
    await logBridge(logContext, "info", "Preparing a pending Codex request", {
      requestId: request.requestId || "unknown",
      kind: request.kind,
      attachments: request.attachments.length,
      attempts: request.attempts,
      trigger,
      readiness: readinessOptionsForLog(request.readiness),
    });

    if (request.agentHandoffV2) {
      // A request may sit pending while the user opens Codex.  Re-validate
      // the bundle and every attachment immediately before any IDE command
      // so changed files cannot inherit an earlier immutable receipt.
      await validateAgentHandoffV2Bundle(request.agentHandoffV2);
    }
    await validateRequestWorkspaceAndAttachments(
      request.filePath,
      request.workspace,
      request.attachments,
      request.agentHandoffV2,
    );
    await validateAttachmentManifestBeforeComposer(
      request.workspace,
      request.attachmentManifest,
      request.agentHandoffV2,
    );
    const result = await prepareCodexComposer(
      request.message,
      request.composerMessage,
      request.attachments,
      logContext,
      request.readiness,
      request.agentHandoffV2,
      request.workspace,
      request.attachmentManifest,
    );
    const preparedExperiment = preparedAgentHandoffV2(
      request.agentHandoffV2,
    );
    request.pendingFinalEvent = {
      status: result.status,
      details: result.details,
      agentHandoffV2: preparedExperiment,
    };
    const finalMarkerWritten = await writeBridgeEvent(
      request.filePath,
      request.requestId,
      result.status,
      result.details,
      preparedExperiment,
      pendingEventMetadata(request),
    );
    if (!finalMarkerWritten) {
      request.lastError =
        "The files are attached and the prompt is copied, but the final marker was not saved.";
      void vscode.window.showErrorMessage(
        "Screph Codex Bridge: the files are attached and the prompt is copied. "
        + "The request is kept only to write the status again.",
      );
      return;
    }
    request.pendingFinalEvent = undefined;
    request.lastError = undefined;
    pendingRequests.delete(request.key);
    markProcessed(request.key);
    await logBridge(logContext, "info", "The Codex context is ready for the user", {
      status: result.status,
      attachedCount: result.attachedCount,
      details: result.details,
    });
  } catch (error) {
    const status =
      error instanceof BridgeError ? error.status : "failed_unexpected_bridge_error";
    const details = stringifyError(error);
    const retryable = !NON_RETRYABLE_PREPARATION_STATUSES.has(status);
    request.lastError = details;
    const failureMarkerWritten = await writeBridgeEvent(
      request.filePath,
      request.requestId,
      status,
      details,
      request.agentHandoffV2,
      pendingEventMetadata(request),
    );
    if (!retryable && failureMarkerWritten) {
      request.lastError = undefined;
      pendingRequests.delete(request.key);
      markProcessed(request.key);
    }
    await logBridge(logContext, "error", "Failed to prepare a pending Codex request", {
      status,
      details,
      attempts: request.attempts,
      retryable,
    });
    void vscode.window.showErrorMessage(
      userFacingBridgeFailure(status, details, {
        retryable,
        partialComposerPossible: !retryable,
      }),
    );
  } finally {
    sendingKey = null;
    updatePendingStatusBar();
  }
}

async function preparePendingForUser(trigger = "user_command"): Promise<void> {
  let request = getNewestPendingRequest();
  if (!request) {
    void vscode.window.showWarningMessage(
      "Screph Codex Bridge: no pending Codex context.",
    );
    return;
  }
  if (pendingRequests.size > 1) {
    const choices = Array.from(pendingRequests.values())
      .sort((left, right) => right.queuedAt - left.queuedAt)
      .map((candidate, index) => ({
        label: candidate.lastError
          ? (
            `${index === 0 ? "$(star-full) Latest · " : ""}`
            + (
              candidate.pendingFinalEvent
                ? "$(save) Save prepared status"
                : "$(warning) Retry failed task"
            )
          )
          : `${index === 0 ? "$(star-full) Latest · " : ""}$(comment-discussion) Prepare task`,
        description: [
          requestKindLabel(candidate.kind),
          ...(candidate.projectLabel ? [candidate.projectLabel] : []),
          path.basename(path.normalize(candidate.workspace)) || "workspace",
          new Date(candidate.queuedAt).toLocaleTimeString(),
        ].join(" · "),
        detail: candidate.lastError
          ? `${candidate.kind} · ${candidate.requestId || "unknown"} · ${candidate.lastError}`
          : (
            `${candidate.kind} · ${candidate.requestId || "unknown"} · `
            + "attach files, copy prompt, paste it, then press Send"
          ),
        request: candidate,
      }));
    const selected = await vscode.window.showQuickPick(choices, {
      placeHolder: "Choose the Screph task to prepare in Codex",
      ignoreFocusOut: true,
    });
    if (!selected) {
      return;
    }
    request = selected.request;
  }
  await prepareOnePendingRequest(request, trigger);
}

async function openCodexOnly(): Promise<void> {
  try {
    await waitForCodexCommandSurface(null);
    await openCodexSidebarWithRetry(
      "Opening the Codex sidebar at the user's command",
      null,
      CODEX_OPEN_SIDEBAR_TOTAL_TIMEOUT_MS,
    );
  } catch (error) {
    void vscode.window.showErrorMessage(
      `Screph Codex Bridge: ${stringifyError(error)}`,
    );
  }
}

async function clearPendingRequests(): Promise<void> {
  const activeKey = sendingKey;
  // Mark keys before any await so FileSystemWatcher and in-flight validation
  // cannot reinsert a dismissed request.
  for (const key of inFlight) {
    if (key !== sendingKey) {
      markCancelled(key);
    }
  }
  const requests = Array.from(pendingRequests.values()).filter(
    (request) => request.key !== activeKey,
  );
  for (const request of requests) {
    markCancelled(request.key);
    markProcessed(request.key);
    pendingRequests.delete(request.key);
  }
  updatePendingStatusBar();
  if (activeKey) {
    void vscode.window.showWarningMessage(
      "Screph Codex Bridge: one preparation is already in progress; "
      + "only queued tasks were dismissed.",
    );
  }
  for (const request of requests) {
    const cancelledMarkerWritten = await writeBridgeEvent(
      request.filePath,
      request.requestId,
      "cancelled_user",
      (
        "Queued Screph bridge request was cancelled. This does not remove "
        + "files already attached or text already typed in Codex."
      ),
      request.agentHandoffV2,
      pendingEventMetadata(request),
    );
    if (!cancelledMarkerWritten) {
      forgetCancelled(request.key);
      forgetProcessed(request.key);
      request.lastError =
        "The cancellation could not be saved; the request is returned to the queue.";
      rememberPendingRequest(request);
      void vscode.window.showErrorMessage(
        "Screph Codex Bridge: the cancellation could not be saved. "
        + "The request is returned to the queue.",
      );
      continue;
    }
  }
}

function pumpWatcherAdmissionQueue(): void {
  while (
    watcherAdmissionWorkers < MAX_WATCHER_ADMISSION_WORKERS
    && watcherAdmissionQueue.size > 0
  ) {
    const next = watcherAdmissionQueue.entries().next().value as
      | [string, { filePath: string; source: QueueSource }]
      | undefined;
    if (!next) {
      return;
    }
    const [key, item] = next;
    watcherAdmissionQueue.delete(key);
    watcherAdmissionWorkers += 1;
    void queueRequest(item.filePath, item.source)
      .catch((error) => {
        output.appendLine(
          `Watcher admission failed for ${item.filePath}: ${stringifyError(error)}`,
        );
      })
      .finally(() => {
        watcherAdmissionWorkers -= 1;
        if (watcherAdmissionQueue.size < MAX_WATCHER_ADMISSION_QUEUE) {
          watcherAdmissionOverflowWarned = false;
        }
        pumpWatcherAdmissionQueue();
      });
  }
}

function enqueueWatcherRequest(
  filePath: string,
  source: QueueSource,
): void {
  const key = requestKey(filePath);
  if (
    processed.has(key)
    || cancelled.has(key)
    || inFlight.has(key)
    || pendingRequests.has(key)
    || watcherAdmissionQueue.has(key)
  ) {
    return;
  }
  if (watcherAdmissionQueue.size >= MAX_WATCHER_ADMISSION_QUEUE) {
    if (!watcherAdmissionOverflowWarned) {
      watcherAdmissionOverflowWarned = true;
      const message = (
        "Screph Codex Bridge: watcher admission queue is full; "
        + "additional events are deferred until the next startup scan."
      );
      output.appendLine(message);
      void vscode.window.showWarningMessage(message);
    }
    return;
  }
  watcherAdmissionQueue.set(key, { filePath, source });
  pumpWatcherAdmissionQueue();
}

function createWatcher(
  folder: vscode.WorkspaceFolder,
): void {
  const key = requestKey(folder.uri.fsPath);
  if (workspaceWatchers.has(key)) return;
  const pattern = new vscode.RelativePattern(folder, "codex_artifacts/requests/*.json");
  const watcher = vscode.workspace.createFileSystemWatcher(pattern);
  const onEvent = (uri: vscode.Uri) => {
    enqueueWatcherRequest(uri.fsPath, "watcher");
  };
  watcher.onDidCreate(onEvent);
  watcher.onDidChange(onEvent);
  workspaceWatchers.set(key, watcher);
}

async function findRootRequestFiles(
  folder: vscode.WorkspaceFolder,
): Promise<string[]> {
  const requestsDir = path.join(
    folder.uri.fsPath,
    "codex_artifacts",
    "requests",
  );
  const requestNames: string[] = [];
  let inspectedEntries = 0;
  let directoryCapReached = false;
  try {
    const directory = await fs.opendir(requestsDir);
    for await (const entry of directory) {
      inspectedEntries += 1;
      if (entry.isFile() && entry.name.toLowerCase().endsWith(".json")) {
        requestNames.push(entry.name);
      }
      if (inspectedEntries >= MAX_STARTUP_DIRECTORY_ENTRIES) {
        directoryCapReached = true;
        break;
      }
    }
  } catch (error: any) {
    if (error && error.code === "ENOENT") {
      output.appendLine(`Codex requests dir not found: ${requestsDir}`);
      return [];
    }
    throw new BridgeError(
      "failed_scan_requests",
      `Failed to read the Codex requests dir ${requestsDir}: ${stringifyError(error)}`,
    );
  }
  const requestFiles = requestNames
    .sort((left, right) => right.localeCompare(left))
    .map((name) => path.join(requestsDir, name));
  if (directoryCapReached) {
    output.appendLine(
      (
        "Codex startup scan reached the hard cap of the directory "
        + `${MAX_STARTUP_DIRECTORY_ENTRIES}; the remaining entries were not loaded`
      ),
    );
  }
  if (requestFiles.length > MAX_STARTUP_SCAN_REQUESTS) {
    output.appendLine(
      (
        `Codex startup scan is limited to ${MAX_STARTUP_SCAN_REQUESTS} request files; `
        + `skipped ${requestFiles.length - MAX_STARTUP_SCAN_REQUESTS}`
      ),
    );
  }
  return requestFiles.slice(0, MAX_STARTUP_SCAN_REQUESTS);
}

async function scanExistingRequests(): Promise<void> {
  const folders = vscode.workspace.workspaceFolders || [];
  let total = 0;
  for (const folder of folders) {
    const files = await findRootRequestFiles(folder);
    total += files.length;
    output.appendLine(
      `Scanning Codex requests: workspace=${folder.uri.fsPath} found ${files.length}`,
    );
    for (const filePath of files) {
      await queueRequest(filePath, "startup");
    }
  }
  output.appendLine(`Scanning Codex requests finished: total ${total}`);
  updatePendingStatusBar();
}

async function scanExistingRequestsWithErrors(): Promise<void> {
  try {
    await scanExistingRequests();
  } catch (error) {
    const details = stringifyError(error);
    output.appendLine(`Codex requests scan error: ${details}`);
    void vscode.window.showErrorMessage(`Screph Codex Bridge: ${details}`);
  }
}

export function activate(context: vscode.ExtensionContext): void {
  output.show(true);
  output.appendLine("Screph Codex Bridge activate()");
  createPendingStatusBar(context);
  startBridgeWindowStateHeartbeat(context);
  const folders = vscode.workspace.workspaceFolders || [];
  for (const folder of folders) {
    createWatcher(folder);
  }
  context.subscriptions.push(
    new vscode.Disposable(() => {
      for (const watcher of workspaceWatchers.values()) watcher.dispose();
      workspaceWatchers.clear();
    }),
    vscode.workspace.onDidChangeWorkspaceFolders((event) => {
      for (const folder of event.removed) {
        const key = requestKey(folder.uri.fsPath);
        workspaceWatchers.get(key)?.dispose();
        workspaceWatchers.delete(key);
      }
      for (const folder of event.added) {
        createWatcher(folder);
        void writeBridgeWindowState(folder, "workspace_added");
      }
      if (event.added.length) void scanExistingRequestsWithErrors();
    }),
  );
  context.subscriptions.push(
    vscode.commands.registerCommand("screph.codex.processRequests", async () => {
      await scanExistingRequestsWithErrors();
    }),
    vscode.commands.registerCommand(
      "screph.codex.preparePendingForUser",
      async () => {
        await preparePendingForUser();
      },
    ),
    vscode.commands.registerCommand("screph.codex.openCodex", async () => {
      await openCodexOnly();
    }),
    vscode.commands.registerCommand("screph.codex.clearPending", async () => {
      await clearPendingRequests();
    }),
  );
  void scanExistingRequestsWithErrors();
}

export function deactivate(): void {}
