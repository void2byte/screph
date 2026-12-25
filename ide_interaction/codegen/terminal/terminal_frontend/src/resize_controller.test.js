import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ResizeController } from './resize_controller.js';

function clock() {
  let nextId = 0;
  const jobs = new Map();
  return {
    schedule(callback) { const id = ++nextId; jobs.set(id, callback); return id; },
    cancel(id) { jobs.delete(id); },
    fire() { const callbacks = [...jobs.values()]; jobs.clear(); callbacks.forEach(fn => fn()); },
    get pending() { return jobs.size; },
  };
}

test('small buffers resize both axes immediately and ignore hidden zero dimensions', () => {
  const sizes = [];
  let visible = true;
  const timer = clock();
  const controller = new ResizeController({
    apply: (cols, rows) => sizes.push([cols, rows]), bufferLength: () => 3,
    isVisible: () => visible, schedule: timer.schedule, cancel: timer.cancel,
  });
  controller.resize(80, 24);
  visible = false;
  controller.resize(0, 0);
  controller.resize(100, 30);
  assert.deepEqual(sizes, [[80, 24]]);
  visible = true;
  controller.flush();
  assert.deepEqual(sizes, [[80, 24], [100, 30]]);
});

test('large buffers apply rows now and only the latest columns after debounce', () => {
  const sizes = [];
  const timer = clock();
  const controller = new ResizeController({
    apply: (cols, rows) => sizes.push([cols, rows]), bufferLength: () => 250,
    isVisible: () => true, schedule: timer.schedule, cancel: timer.cancel,
  });
  controller.resize(80, 24);
  controller.resize(90, 30);
  controller.resize(100, 32);
  assert.deepEqual(sizes, [[80, 24], [80, 30], [80, 32]]);
  assert.equal(timer.pending, 1);
  timer.fire();
  assert.deepEqual(sizes.at(-1), [100, 32]);
});

test('dispose cancels late resize callbacks', () => {
  const sizes = [];
  const timer = clock();
  const controller = new ResizeController({
    apply: (cols, rows) => sizes.push([cols, rows]), bufferLength: () => 300,
    isVisible: () => true, schedule: timer.schedule, cancel: timer.cancel,
  });
  controller.resize(80, 24);
  controller.resize(120, 26);
  controller.dispose();
  timer.fire();
  controller.flush();
  assert.deepEqual(sizes, [[80, 24], [80, 26]]);
  assert.equal(timer.pending, 0);
});
