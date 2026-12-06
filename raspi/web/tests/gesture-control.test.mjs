import test from 'node:test';
import assert from 'node:assert/strict';
import { api } from '../js/api.js';
import { describeGestureControl, startGestureControl } from '../js/gesture-control.js';

test('distinguishes wake, listening, camera and paused states', () => {
  const view = (mode, remainingSeconds) => describeGestureControl({ mode, remainingSeconds });
  assert.equal(view('waiting_for_wake').label, 'Waiting for wake gesture');
  assert.equal(view('camera_waiting').label, 'Waiting for camera');
  assert.equal(view('paused', 5).paused, true);
  assert.equal(view('paused', 5).seconds, null);
  assert.equal(view('listening', 1.2).seconds, 2);
  assert.equal(view('listening', null).seconds, null);
});

test('missing or unknown status never enables the control', () => {
  assert.equal(describeGestureControl(null).canToggle, false);
  assert.equal(describeGestureControl({ mode: '__proto__' }).canToggle, false);
});

test('foreground refresh supersedes old reads and serializes state with a toggle', async t => {
  const document = new EventTarget();
  const elements = new Map();
  document.getElementById = id => {
    if (!elements.has(id)) elements.set(id, Object.assign(new EventTarget(), { dataset: {} }));
    return elements.get(id);
  };
  const setHidden = hidden => {
    document.hidden = hidden;
    document.dispatchEvent(new Event('visibilitychange'));
  };
  const reads = [], writes = [];
  t.mock.method(api, 'get', () => new Promise(resolve => reads.push(resolve)));
  t.mock.method(api, 'post', (_path, body) => new Promise(resolve => writes.push({ body, resolve })));
  let tick;
  t.mock.method(globalThis, 'setInterval', callback => { tick = callback; });
  const flush = () => new Promise(resolve => setImmediate(resolve));
  globalThis.document = document;
  t.after(() => { delete globalThis.document; });
  document.hidden = true;
  startGestureControl();
  tick();
  assert.equal(reads.length, 0);

  setHidden(false);
  const toggle = document.getElementById('gesture-control-toggle');
  assert.equal(toggle.disabled, true);
  reads[0]({ mode: 'listening' });
  await flush();
  tick(); // An ordinary poll is in flight when the phone is locked.
  setHidden(true);
  tick();
  assert.equal(reads.length, 2);
  setHidden(false);
  assert.equal(toggle.disabled, true);
  reads[2]({ mode: 'paused' });
  await flush();
  assert.equal(toggle.textContent, 'Resume gestures');
  assert.equal(toggle.disabled, false);
  tick();
  reads[1]({ mode: 'listening' });
  await flush();
  tick();
  assert.equal(reads.length, 4);
  assert.equal(toggle.textContent, 'Resume gestures');

  toggle.dispatchEvent(new Event('click'));
  assert.deepEqual(writes[0].body, { paused: false });
  writes[0].resolve({ mode: 'listening' });
  await flush();
  reads[3]({ mode: 'paused' });
  await flush();
  assert.equal(toggle.textContent, 'Pause gestures');

  toggle.dispatchEvent(new Event('click'));
  setHidden(true);
  setHidden(false);
  assert.equal(reads.length, 5);
  reads[4]({ mode: 'listening' }); // This refresh raced the unfinished write.
  await flush();
  assert.equal(toggle.disabled, true);
  writes[1].resolve({ mode: 'paused' });
  await flush();
  assert.equal(toggle.disabled, true);
  reads[5]({ mode: 'paused' });
  await flush();
  assert.equal(toggle.disabled, false);
  assert.equal(toggle.textContent, 'Resume gestures');
});
