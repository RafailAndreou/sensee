import { test } from 'node:test';
import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';
import { api } from '../js/api.js';
import { showDirectTV } from '../js/direct-tv.js';

test('discovery needs explicit selection and request, and failed confirmation keeps address and error', async t => {
  const dom = new JSDOM('<div id="modal-root"></div>');
  globalThis.document = dom.window.document;
  t.after(() => { delete globalThis.document; dom.window.close(); });
  const host = '192.168.1.25';
  t.mock.method(api, 'get', async () => ({ devices: [{name:'Den TV', host}] }));
  const post = t.mock.method(api, 'post', async path => {
    if (path.endsWith('/confirm')) throw new Error('Code rejected');
    return { flow:'fixture' };
  });
  showDirectTV(() => assert.fail('Rejected TV became available'));
  await new Promise(setImmediate);
  document.querySelector('[data-devices] button').click();
  assert.equal(post.mock.callCount(), 0);
  const form = document.querySelector('[data-address]');
  assert.equal(form.elements.host.value, host);
  await form.onsubmit({preventDefault() {}});
  const pin = document.querySelector('[data-code]');
  pin.elements.code.value = 'ABC123';
  await pin.onsubmit({preventDefault() {}});
  assert.equal(pin.elements.code.value, '');
  assert.equal(document.querySelector('[role=status]').textContent, 'Code rejected');
  document.querySelector('[data-restart]').click();
  assert.equal(form.hidden, false);
  assert.equal(form.elements.host.value, host);
  document.querySelector('.modal-close').click();
});
