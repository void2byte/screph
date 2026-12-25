'use strict';

const vscode = require('vscode');

const CODEX_ADD_FILE_COMMAND = 'chatgpt.addFileToThread';
const CODEX_OPEN_SIDEBAR_COMMAND = 'chatgpt.openSidebar';

function activate(context) {
  const outputChannel = vscode.window.createOutputChannel('Codex Context Bridge');

  context.subscriptions.push(outputChannel);

  context.subscriptions.push(
    vscode.commands.registerCommand('codexDnd.addActiveFile', async () => {
      const activeUri = vscode.window.activeTextEditor?.document?.uri;
      await addUrisToCodex(activeUri ? [activeUri] : [], outputChannel, {
        source: 'active-file'
      });
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('codexDnd.addUrisToCodex', async (...args) => {
      await addUrisToCodex(normalizeUriArguments(args), outputChannel, {
        source: 'context-menu'
      });
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('codexDnd.openCodexSidebar', async () => {
      await openCodexSidebar(outputChannel);
    })
  );
}

function deactivate() {}

async function addUrisToCodex(candidateUris, outputChannel, options) {
  const source = options?.source || 'unknown';
  const uniqueUris = dedupeFileUris(candidateUris);

  if (uniqueUris.length === 0) {
    if (source !== 'silent') {
      vscode.window.showWarningMessage('No file was selected to add to Codex.');
    }
    return;
  }

  const hasCodex = await ensureCodexCommandAvailable();
  if (!hasCodex) {
    vscode.window.showErrorMessage(
      'OpenAI Codex extension is not available. Install or enable it first.'
    );
    return;
  }

  const checked = await classifyUris(uniqueUris, outputChannel);
  const files = checked.files;
  const skipped = checked.skipped;
  const failures = [];
  let addedCount = 0;

  if (files.length === 0) {
    vscode.window.showWarningMessage(
      skipped.length > 0
        ? 'Only files are supported right now. Folders were skipped.'
        : 'The selected resources did not resolve to readable files.'
    );
    return;
  }

  await openCodexSidebar(outputChannel, { silent: true });

  for (const uri of files) {
    try {
      await vscode.commands.executeCommand(CODEX_ADD_FILE_COMMAND, uri);
      addedCount += 1;
    } catch (error) {
      const message = `${uri.fsPath}: ${formatError(error)}`;
      failures.push(message);
      outputChannel.appendLine(`[forward:${source}] ${message}`);
    }
  }

  if (addedCount > 0) {
    vscode.window.setStatusBarMessage(
      `Codex: added ${addedCount} file${addedCount === 1 ? '' : 's'}`,
      4000
    );
  }

  if (failures.length > 0) {
    outputChannel.show(true);
    vscode.window.showErrorMessage(
      `Codex Context Bridge added ${addedCount} file(s), but ${failures.length} failed. See the "Codex Context Bridge" output for details.`
    );
  }
}

async function openCodexSidebar(outputChannel, options = {}) {
  try {
    await vscode.commands.executeCommand(CODEX_OPEN_SIDEBAR_COMMAND);
  } catch (error) {
    outputChannel.appendLine(`[open-sidebar] ${formatError(error)}`);
    if (!options.silent) {
      vscode.window.showErrorMessage(
        'OpenAI Codex extension is not available. Install or enable it first.'
      );
    }
  }
}

async function ensureCodexCommandAvailable() {
  const commands = await vscode.commands.getCommands(true);
  return commands.includes(CODEX_ADD_FILE_COMMAND);
}

async function classifyUris(uris, outputChannel) {
  const files = [];
  const skipped = [];

  for (const uri of uris) {
    try {
      const stat = await vscode.workspace.fs.stat(uri);
      if ((stat.type & vscode.FileType.File) === vscode.FileType.File) {
        files.push(uri);
      } else {
        skipped.push(uri);
      }
    } catch (error) {
      outputChannel.appendLine(`[stat] ${uri.toString()} -> ${formatError(error)}`);
    }
  }

  return { files, skipped };
}

function normalizeUriArguments(args) {
  const uris = [];

  const visit = (value) => {
    if (!value) {
      return;
    }

    if (Array.isArray(value)) {
      for (const item of value) {
        visit(item);
      }
      return;
    }

    if (value instanceof vscode.Uri) {
      uris.push(value);
      return;
    }

    if (typeof value === 'object' && typeof value.fsPath === 'string') {
      try {
        uris.push(vscode.Uri.file(value.fsPath));
      } catch {
        // Ignore malformed URI-like objects.
      }
    }
  };

  for (const arg of args) {
    visit(arg);
  }

  return uris;
}

function dedupeFileUris(uris) {
  const seen = new Set();
  const unique = [];

  for (const uri of uris) {
    if (!uri || uri.scheme !== 'file') {
      continue;
    }

    const key = uri.toString();
    if (seen.has(key)) {
      continue;
    }

    seen.add(key);
    unique.push(uri);
  }

  return unique;
}

function formatError(error) {
  if (error instanceof Error) {
    return error.message;
  }
  return String(error);
}

module.exports = {
  activate,
  deactivate
};
