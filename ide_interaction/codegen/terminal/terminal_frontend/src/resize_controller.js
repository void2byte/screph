/* Copyright (c) Microsoft Corporation. Licensed under the MIT License.
 * Adapted from VS Code TerminalResizeDebouncer, commit
 * 90da900128e93064765cc94c989059265443b389. See ../../README.md. */

const LONG_BUFFER_THRESHOLD = 200;
const HORIZONTAL_DELAY_MS = 100;

export class ResizeController {
  constructor({ apply, bufferLength, isVisible, schedule = setTimeout, cancel = clearTimeout }) {
    this.apply = apply;
    this.bufferLength = bufferLength;
    this.isVisible = isVisible;
    this.schedule = schedule;
    this.cancel = cancel;
    this.latest = null;
    this.current = null;
    this.timer = null;
    this.disposed = false;
  }

  resize(cols, rows, immediate = false) {
    if (this.disposed || !Number.isInteger(cols) || !Number.isInteger(rows) || cols < 2 || rows < 2) {
      return;
    }
    this.latest = { cols, rows };
    if (!this.isVisible()) {
      return;
    }
    if (immediate || this.bufferLength() < LONG_BUFFER_THRESHOLD || !this.current) {
      this._cancelTimer();
      this._apply(cols, rows);
      return;
    }

    // Vertical changes are cheap; horizontal reflow waits for the latest width.
    this._apply(this.current.cols, rows);
    this._cancelTimer();
    if (this.current.cols !== cols) {
      this.timer = this.schedule(() => {
        this.timer = null;
        if (!this.disposed && this.isVisible() && this.latest) {
          this._apply(this.latest.cols, this.latest.rows);
        }
      }, HORIZONTAL_DELAY_MS);
    }
  }

  flush() {
    if (this.disposed || !this.latest || !this.isVisible()) {
      return;
    }
    this._cancelTimer();
    this._apply(this.latest.cols, this.latest.rows);
  }

  dispose() {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this._cancelTimer();
    this.latest = null;
  }

  _apply(cols, rows) {
    if (this.current?.cols === cols && this.current?.rows === rows) {
      return;
    }
    this.current = { cols, rows };
    this.apply(cols, rows);
  }

  _cancelTimer() {
    if (this.timer !== null) {
      this.cancel(this.timer);
      this.timer = null;
    }
  }
}
