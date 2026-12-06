import { api } from './api.js';
import { t } from './i18n.js';

const labels = {
  paused: 'Gestures paused',
  camera_waiting: 'Waiting for camera',
  waiting_for_wake: 'Waiting for wake gesture',
  listening: 'Listening for gestures',
};

export function describeGestureControl(status) {
  if (!status || !Object.hasOwn(labels, status.mode)) {
    return { label: 'Gesture status unavailable', seconds: null, canToggle: false, paused: false };
  }
  const seconds = status.mode === 'listening' && Number.isFinite(status.remainingSeconds)
    ? Math.max(0, Math.ceil(status.remainingSeconds))
    : null;
  return { label: labels[status.mode], seconds, canToggle: true, paused: status.mode === 'paused' };
}

export function startGestureControl() {
  const panel = document.getElementById('gesture-control');
  const label = document.getElementById('gesture-control-label');
  const countdown = document.getElementById('gesture-control-countdown');
  const toggle = document.getElementById('gesture-control-toggle');
  const error = document.getElementById('gesture-control-error');
  if (!panel || !label || !countdown || !toggle || !error) return;

  let current = null, version = 0, pendingWrite = false, readingVersion = null;
  function render() {
    const view = describeGestureControl(current);
    panel.dataset.mode = current?.mode ?? 'unknown';
    label.textContent = t(view.label);
    countdown.textContent = view.seconds === null ? '' : `${view.seconds}s`;
    const action = view.paused ? 'Resume gestures' : 'Pause gestures';
    toggle.textContent = t(action);
    toggle.disabled = pendingWrite || !view.canToggle;
  }

  async function check() {
    if (document.hidden || readingVersion === version) return;
    readingVersion = version;
    const before = version;
    try {
      const status = await api.get('/gesture-control');
      if (before === version && !pendingWrite) {
        current = status;
        error.textContent = '';
      }
    } catch {
      if (before === version && !pendingWrite) current = null;
    } finally {
      if (readingVersion === before) readingVersion = null;
      if (before === version) render();
    }
  }

  toggle.addEventListener('click', async () => {
    const view = describeGestureControl(current);
    if (!view.canToggle || pendingWrite) return;
    const writeVersion = ++version;
    pendingWrite = true;
    error.textContent = '';
    render();
    try {
      const status = await api.post('/gesture-control', { paused: !view.paused });
      if (version === writeVersion) current = status;
    } catch {
      current = null;
      error.textContent = t('Could not confirm the change. Checking again…');
    } finally {
      pendingWrite = false;
      render();
      if (version !== writeVersion) {
        // A foreground refresh may have reached the server before this write.
        ++version;
        check();
      }
    }
  });

  document.addEventListener('visibilitychange', () => {
    ++version;
    current = null;
    render();
    check();
  });
  document.addEventListener('sensee:language', render);
  check();
  setInterval(() => {
    if (!pendingWrite) check();
  }, 1000);
}
