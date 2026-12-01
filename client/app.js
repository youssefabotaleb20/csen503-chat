/** Protocol A's browser transport and reliability, using the starter chat UI. */
const token = localStorage.getItem('token');
let username = localStorage.getItem('user');
if (!username && !token) {
  try {
    username = prompt('Your name?');
  } catch {
    // Some embedded browsers disable JavaScript dialogs.
  }
}
username ||= 'guest';
const me = (token ? username : username.trim().slice(0, 20)) || 'guest';
localStorage.setItem('user', me);

const log = document.getElementById('log');
const statusEl = document.getElementById('status');
const cacheKey = `chat:ws:v1:${encodeURIComponent(me)}`;
const pendingPrefix = `${cacheKey}:pending:`;
const rows = new Map();
const messages = new Map();
const pending = new Map();
let storeId;
let lastSeq = 0;
let ws;
let ready = false;
let authFailed = false;
let reconnectTimer;

function readStorage(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}

function saveStorage(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (error) {
    console.warn('Could not save chat data on this device.', error);
  }
}

function show(m, state = '') {
  let row = rows.get(m.id);
  if (!row) {
    row = document.createElement('div');
    row.append(document.createElement('small'), document.createElement('span'),
      document.createElement('small'));
    rows.set(m.id, row);
    log.appendChild(row);
    log.scrollTop = log.scrollHeight;
  }
  row.className = 'msg' + (m.from === me ? ' mine' : '');
  row.dataset.delivery = state;
  const [header, body, delivery] = row.children;
  header.textContent = `${m.from} → ${m.to} · ${new Date(m.ts).toLocaleTimeString()}`;
  body.textContent = m.body;
  delivery.textContent = state;
}

function saveHistory() {
  saveStorage(cacheKey, { storeId, lastSeq, messages: [...messages.values()] });
}

function remember(m) {
  messages.set(m.id, m);
  lastSeq = Math.max(lastSeq, m.seq);
  const queued = pending.get(m.id);
  show(m, queued ? queued.error || 'Pending' : m.from === me ? '✓ Delivered' : '');
}

function sendPending() {
  if (!ready || ws.readyState !== WebSocket.OPEN) return;
  for (const { frame, error } of pending.values()) {
    if (!error) ws.send(JSON.stringify(frame));
  }
}

function setStatus(text, online = false) {
  statusEl.textContent = text;
  statusEl.className = online ? 'on' : 'off';
}

function connect() {
  if (authFailed || (ws && ws.readyState < WebSocket.CLOSING)) return;
  clearTimeout(reconnectTimer);
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const socket = new WebSocket(`${protocol}//${location.host}/ws`);
  ws = socket;
  setStatus('Connecting');

  socket.onopen = () => {
    socket.send(JSON.stringify({
      v: 1, type: 'hello', last_seq: lastSeq, store_id: storeId,
      ...(token ? { token } : { from: me }),
    }));
  };
  socket.onmessage = (event) => {
    if (socket !== ws) return;
    const frame = JSON.parse(event.data);
    if (frame.type === 'history') {
      if (storeId !== frame.store_id) {
        storeId = frame.store_id;
        lastSeq = 0;
        messages.clear();
        rows.clear();
        log.replaceChildren();
      }
      frame.body.forEach(remember);
      for (const item of pending.values()) {
        show(messages.get(item.frame.id) || item.preview, item.error || 'Pending');
      }
      saveHistory();
      ready = true;
      setStatus('Online', true);
      sendPending();
    } else if (frame.type === 'msg') {
      remember(frame);
      saveHistory();
    } else if (frame.type === 'ack') {
      const item = pending.get(frame.id);
      if (!item) return;
      pending.delete(frame.id);
      localStorage.removeItem(pendingPrefix + frame.id);
      show(messages.get(frame.id) || item.preview, '✓ Delivered');
    } else if (frame.type === 'error') {
      const item = pending.get(frame.id);
      if (item) {
        item.error = frame.body;
        saveStorage(pendingPrefix + frame.id, item);
        show(item.preview, item.error);
      } else if (frame.code === 'invalid_token') {
        authFailed = true;
        socket.close();
        setStatus('Sign in required');
      } else {
        console.warn('Server rejected a frame.', frame.body);
      }
    }
  };
  socket.onclose = () => {
    if (socket !== ws) return;
    ready = false;
    if (authFailed) return;
    setStatus('Offline');
    reconnectTimer = setTimeout(connect, 1000);
  };
}

function sendMessage(to, body) {
  const id = crypto.randomUUID?.() || `${me}-${Date.now()}-${Math.random()}`;
  const frame = { v: 1, type: 'msg', id, to, body };
  const item = { frame, preview: { ...frame, from: me, ts: Date.now() } };
  pending.set(id, item);
  saveStorage(pendingPrefix + id, item);
  show(item.preview, 'Pending');
  if (ready && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(frame));
}

document.getElementById('composer').onsubmit = (event) => {
  event.preventDefault();
  const text = document.getElementById('text');
  if (!text.value.trim()) return;
  sendMessage(document.getElementById('to').value.trim() || 'all', text.value);
  text.value = '';
};

const cached = readStorage(cacheKey, {});
if (cached.storeId) {
  storeId = cached.storeId;
  (cached.messages || []).forEach(remember);
}
for (const key of Object.keys(localStorage)) {
  if (!key.startsWith(pendingPrefix)) continue;
  const item = readStorage(key, null);
  if (!item?.frame || !item.preview) continue;
  pending.set(item.frame.id, item);
  show(messages.get(item.frame.id) || item.preview, item.error || 'Pending');
}

window.addEventListener('online', connect);
window.addEventListener('offline', () => {
  ready = false;
  setStatus('Offline');
  ws?.close();
});
setInterval(sendPending, 2000);
connect();
