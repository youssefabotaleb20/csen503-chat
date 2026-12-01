/**
 * Phone client for Protocol A (custom JSON over WebSocket).
 * Reconnects automatically, so a phone that went offline catches up from
 * the server's history without a manual refresh.
 */
const me = localStorage.getItem('user') || prompt('Your name?') || 'guest';
localStorage.setItem('user', me);

const log = document.getElementById('log');
const statusEl = document.getElementById('status');
const seen = new Set(); // message ids already shown -> no duplicates on screen
let ws;

function show(m) {
  if (seen.has(m.id)) return;
  seen.add(m.id);
  const div = document.createElement('div');
  div.className = 'msg' + (m.from === me ? ' mine' : '');
  div.innerHTML = `<small></small><span></span>`;
  div.querySelector('small').textContent = `${m.from} → ${m.to} · ${new Date(m.ts).toLocaleTimeString()}`;
  div.querySelector('span').textContent = m.body; // textContent, never innerHTML, for user text
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => {
    statusEl.textContent = 'online'; statusEl.className = 'on';
    ws.send(JSON.stringify({ v: 1, type: 'hello', from: me }));
  };
  ws.onmessage = (e) => {
    const f = JSON.parse(e.data);
    if (f.type === 'history') f.body.forEach(show);
    else if (f.type === 'msg') show(f);
    else if (f.type === 'error') console.warn('server error:', f.body);
    // TODO (Protocol A owner): on 'ack', mark the message delivered and stop resending it.
  };
  ws.onclose = () => {
    statusEl.textContent = 'offline'; statusEl.className = 'off';
    setTimeout(connect, 1000); // retry every second
  };
}

document.getElementById('composer').onsubmit = (e) => {
  e.preventDefault();
  const text = document.getElementById('text');
  if (!text.value.trim() || ws.readyState !== WebSocket.OPEN) return; // TODO: queue while offline
  const m = { v: 1, type: 'msg', id: crypto.randomUUID ? crypto.randomUUID() : `${me}-${Date.now()}-${Math.random()}`,
              from: me, to: document.getElementById('to').value.trim() || 'all', ts: Date.now(), body: text.value };
  ws.send(JSON.stringify(m));
  show(m);
  text.value = '';
};

connect();
