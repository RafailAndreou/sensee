import { api } from './api.js';
import { showModal } from './ui.js';

export function showDirectTV(onReady) {
  showModal(close => {
    const modal = document.createElement('div');
    modal.className = 'modal';
    modal.innerHTML = `<div class="modal-header"><div class="modal-title">Connect Android / Google TV</div>
      <button type="button" class="modal-close" aria-label="Close">×</button></div>
      <div class="modal-body">
        <p>Keep the TV awake and on the same network as Sensee.</p>
        <div class="item-list" data-devices></div>
        <form data-address><label class="field-group">TV IPv4 address
          <input class="field-input" name="host" placeholder="192.168.1.42" required></label>
          <button class="btn btn-primary">Request TV code</button></form>
        <form data-code hidden><label class="field-group">Six-character code shown on the TV
          <input class="field-input" name="code" autocomplete="off" type="password" pattern="[0-9a-fA-F]{6}" maxlength="6" required></label>
          <button class="btn btn-primary">Pair and choose gesture</button>
          <button class="btn btn-ghost" type="button" data-restart>Request another code</button></form>
        <p role="status">Searching for TVs… You can also enter an address.</p></div>`;
    const find = selector => modal.querySelector(selector);
    const address = find('[data-address]'), pin = find('[data-code]'), status = find('[role=status]');
    let flow, started = false;
    const ready = entity => { close(); onReady(entity); };
    find('.modal-close').onclick = close;
    const list = find('[data-devices]');
    function option(label, select) {
      const button = document.createElement('button');
      button.className = 'btn btn-ghost';
      button.textContent = label;
      button.onclick = select;
      list.append(button);
    }
    api.get('/direct-tv/devices').then(({devices, paired, host}) => {
      if (started) return;
      if (paired) {
        option('Use paired TV · ' + host, () => ready(paired));
        address.insertAdjacentText('afterbegin', 'Pairing a different TV replaces this target.');
      }
      for (const tv of devices) option(tv.name + ' · ' + tv.host, () => { address.elements.host.value = tv.host; });
      status.textContent = devices.length ? 'Select a TV, then request its code.' : 'Enter the address from the TV network settings.';
    }).catch(() => { if (!started) status.textContent = 'Discovery unavailable. Enter the TV address.'; });
    address.onsubmit = async event => {
      event.preventDefault();
      started = true;
      const button = address.querySelector('button');
      button.disabled = true;
      status.textContent = 'Requesting a code…';
      try {
        ({flow} = await api.post('/direct-tv/pair', {host: address.elements.host.value.trim()}));
        address.hidden = list.hidden = true;
        pin.hidden = false;
        status.textContent = 'Enter the code displayed on the selected TV.';
        pin.elements.code.focus();
      } catch (error) { status.textContent = error.message; }
      finally { button.disabled = false; }
    };
    find('[data-restart]').onclick = () => {
      pin.reset(); pin.hidden = true; address.hidden = list.hidden = false;
      status.textContent = 'Check the address and request a new code.';
    };
    pin.onsubmit = async event => {
      event.preventDefault();
      const buttons = pin.querySelectorAll('button');
      buttons.forEach(button => { button.disabled = true; });
      try {
        const {entity} = await api.post('/direct-tv/confirm', {flow, code: pin.elements.code.value});
        if (modal.isConnected) ready(entity);
      } catch (error) { status.textContent = error.message; }
      finally { pin.reset(); buttons.forEach(button => { button.disabled = false; }); }
    };
    return modal;
  });
}
