import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import './style.css';
import { ResizeController } from './resize_controller.js';

const root = document.getElementById('terminal');
const themes = {
  dark: { background: '#17191e', foreground: '#e5e8ee', cursor: '#dce4f2', selectionBackground: '#53617b88' },
  light: { background: '#ffffff', foreground: '#20252d', cursor: '#28344a', selectionBackground: '#a8c4eb88' },
};

new QWebChannel(qt.webChannelTransport, (channel) => {
  const bridge = channel.objects.terminalBridge;
  let disposed = false;
  let inputEnabled = false;
  const term = new Terminal({
    allowProposedApi: true,
    allowTransparency: false,
    convertEol: false,
    cursorBlink: true,
    disableStdin: true,
    fontFamily: 'Consolas, "Cascadia Mono", monospace',
    fontSize: 13,
    scrollback: 5000,
    linkHandler: { activate: () => {} },
    theme: themes.dark,
  });
  const fit = new FitAddon();
  term.loadAddon(fit);
  // OSC 52 can write to the clipboard without an explicit user action.
  term.parser.registerOscHandler(52, () => true);
  term.open(root);

  const visible = () => !disposed && document.visibilityState !== 'hidden'
    && root.getBoundingClientRect().width > 0 && root.getBoundingClientRect().height > 0;
  const resize = new ResizeController({
    apply: (cols, rows) => {
      if (disposed) return;
      term.resize(cols, rows);
      bridge.postResize(cols, rows);
    },
    bufferLength: () => term.buffer.active.length,
    isVisible: visible,
  });
  const proposeSize = (immediate = false) => {
    if (!visible()) return;
    const size = fit.proposeDimensions();
    if (size) resize.resize(size.cols, size.rows, immediate);
  };
  const observer = new ResizeObserver(() => proposeSize());
  observer.observe(root);
  const onVisibilityChange = () => proposeSize(true);
  const onPointerDown = () => { if (!disposed) bridge.postActivated(); };
  document.addEventListener('visibilitychange', onVisibilityChange);
  root.addEventListener('pointerdown', onPointerDown);
  root.addEventListener('focusin', onPointerDown);

  term.onData((data) => {
    if (!disposed && inputEnabled) bridge.postInput(data);
  });
  term.onTitleChange((title) => {
    if (!disposed) bridge.postTitle(title);
  });
  term.attachCustomKeyEventHandler((event) => {
    if (event.type !== 'keydown') return true;
    if (event.ctrlKey && event.shiftKey && event.code === 'KeyC') {
      if (term.hasSelection()) bridge.copyText(term.getSelection());
      event.preventDefault();
      return false;
    }
    if (event.ctrlKey && event.shiftKey && event.code === 'KeyV') {
      if (inputEnabled) bridge.requestPaste();
      event.preventDefault();
      return false;
    }
    return true;
  });

  bridge.output_chunk.connect((text, byteCount) => {
    if (disposed) return;
    // Acknowledge only after xterm's renderer has consumed the write.
    term.write(text, () => bridge.outputConsumed(byteCount));
  });
  bridge.input_enabled_changed.connect((enabled) => {
    inputEnabled = enabled;
    term.options.disableStdin = !enabled;
  });
  bridge.theme_changed.connect((dark) => {
    const theme = dark ? themes.dark : themes.light;
    term.options.theme = theme;
    document.body.style.backgroundColor = theme.background;
  });
  bridge.focus_requested.connect(() => { if (!disposed) term.focus(); });
  bridge.clear_requested.connect(() => { if (!disposed) term.clear(); });
  bridge.copy_requested.connect(() => {
    if (!disposed && term.hasSelection()) bridge.copyText(term.getSelection());
  });
  bridge.paste_text.connect((text) => {
    if (!disposed && inputEnabled && text) term.paste(text);
  });
  bridge.resize_requested.connect(() => proposeSize(true));
  bridge.shutdown_requested.connect(() => {
    if (disposed) return;
    disposed = true;
    observer.disconnect();
    document.removeEventListener('visibilitychange', onVisibilityChange);
    root.removeEventListener('pointerdown', onPointerDown);
    root.removeEventListener('focusin', onPointerDown);
    resize.dispose();
    term.dispose();
  });
  bridge.frontendReady();
  requestAnimationFrame(() => proposeSize(true));
});
