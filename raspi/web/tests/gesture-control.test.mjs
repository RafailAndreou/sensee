import test from 'node:test';
import assert from 'node:assert/strict';
import { describeGestureControl } from '../js/gesture-control.js';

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
