/**
 * Phone Web Client (Member D UI + Member B WebSocket + Member C HTTP/SSE).
 *
 * Three screens:
 *   1. #auth-screen  -> Login / Register (/api/login, /api/register), saves token
 *   2. #list-screen  -> Chat list (Public, Groups, Users) with unread badges + New Group
 *   3. #chat-screen  -> Distinct message log for the selected conversation
 */

// ===== 1. State & Storage Helpers =====

let token = localStorage.getItem('token');
let me = localStorage.getItem('user') || '';
let currentChat = null; // null = chat list, 'all' = public, 'group:x' = group, 'sara' = DM

const authScreen = document.getElementById('auth-screen');
const listScreen = document.getElementById('list-screen');
const chatScreen = document.getElementById('chat-screen');
const meBadge = document.getElementById('me-badge');
const logoutBtn = document.getElementById('logout-btn');
const statusEl = document.getElementById('status');
const protocolSelect = document.getElementById('protocol');
const log = document.getElementById('log');
const chatListEl = document.getElementById('chat-list');
const backBtn = document.getElementById('back-btn');
const chatTitleEl = document.getElementById('chat-title');
const chatSubEl = document.getElementById('chat-sub');

const sseTransport = new SSETransport();
let activeProtocol = sessionStorage.getItem('chat:protocol') === 'sse' ? 'sse' : 'ws';
protocolSelect.value = activeProtocol;

const rows = new Map();          // message id -> DOM bubble inside #log
const messages = new Map();      // message id -> stored message object
const pending = new Map();       // message id -> unacknowledged outgoing message
const knownUsers = new Set();    // usernames for Direct Message rows
const onlineUsers = new Set();   // usernames currently connected
const knownGroups = new Map();   // groupName -> array of member usernames
const selectedGroupMembers = new Set();
let lastRead = {};               // chatId -> highest seq the user has opened

const httpInFlight = new Set();
let httpQueueRunning = false;
let storeId;
let lastSeq = 0;
let ws;
let ready = false;
let authFailed = false;
let reconnectTimer;
let directoryTimer;

const cacheKey = () => `chat:ws:v1:${encodeURIComponent(me)}`;
const pendingPrefix = () => `${cacheKey()}:pending:`;
const readKey = () => `chat:read:v1:${encodeURIComponent(me)}`;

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
  } catch (err) {
    console.warn('Storage unavailable.', err);
  }
}

function setStatus(text, state = 'off') {
  statusEl.textContent = text;
  statusEl.className = state === true ? 'on' : state;
}

// ===== 2. Login, Register & Logout =====

const authForm = document.getElementById('auth-form');
const authName = document.getElementById('auth-name');
const authPass = document.getElementById('auth-pass');
const authError = document.getElementById('auth-error');

async function submitAuth(mode) {
  authError.hidden = true;
  const name = authName.value.trim();
  const password = authPass.value;
  if (!name || !password) {
    authError.textContent = 'Please enter both a username and password.';
    authError.hidden = false;
    return;
  }
  try {
    const resp = await fetch(`/api/${mode}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, password }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      authError.textContent = data.detail || 'Authentication failed.';
      authError.hidden = false;
      return;
    }
    me = data.name;
    token = data.token;
    localStorage.setItem('user', me);
    if (token) localStorage.setItem('token', token);
    else localStorage.removeItem('token');
    authPass.value = '';
    startSession();
  } catch {
    authError.textContent = 'Cannot reach server. Check Wi-Fi.';
    authError.hidden = false;
  }
}

function logout(reason = '') {
  if (token) {
    // Tell the server to delete this session; keepalive lets it finish after the page changes.
    fetch('/api/logout', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token }),
      keepalive: true,
    }).catch(() => {});
  }
  disconnectTransport();
  clearInterval(directoryTimer);
  authFailed = true;
  localStorage.removeItem('token');
  localStorage.removeItem('user');
  token = null;
  me = '';
  currentChat = null;
  messages.clear();
  pending.clear();
  rows.clear();
  knownUsers.clear();
  onlineUsers.clear();
  knownGroups.clear();
  log.replaceChildren();
  storeId = undefined;
  lastSeq = 0;

  meBadge.textContent = '';
  logoutBtn.hidden = true;
  listScreen.hidden = true;
  chatScreen.hidden = true;
  authScreen.hidden = false;
  setStatus('Offline', 'off');
  if (reason) {
    authError.textContent = reason;
    authError.hidden = false;
  }
}

authForm.addEventListener('submit', (e) => {
  e.preventDefault();
  submitAuth('login');
});
document.getElementById('register-btn').addEventListener('click', () => submitAuth('register'));
logoutBtn.addEventListener('click', () => logout());

// ===== 3. Distinct Chat Logs, Unread Counts & Chat List =====

/** Map any message to its conversation ID: 'all', 'group:<name>', or '<username>'. */
function chatOf(m) {
  if (m.to === 'all' || m.to.startsWith('group:')) return m.to;
  return m.from === me ? m.to : m.from;
}

function chatLabel(chatId) {
  if (chatId === 'all') return 'Public Room';
  if (chatId.startsWith('group:')) return `#${chatId.slice(6)}`;
  return `@${chatId}`;
}

function chatSubtitle(chatId) {
  if (chatId === 'all') return 'Everyone in the public room';
  if (chatId.startsWith('group:')) {
    const members = knownGroups.get(chatId.slice(6)) || [];
    return members.length ? `Group · ${members.join(', ')}` : 'Group chat';
  }
  return onlineUsers.has(chatId) ? 'Online now' : 'Direct message';
}

function unreadCount(chatId) {
  const seen = lastRead[chatId] || 0;
  let count = 0;
  for (const m of messages.values()) {
    if (chatOf(m) === chatId && m.from !== me && m.seq > seen) count++;
  }
  return count;
}

function totalUnreadExcept(excludedChat = null) {
  let total = 0;
  for (const m of messages.values()) {
    const cid = chatOf(m);
    if (cid !== excludedChat && m.from !== me && m.seq > (lastRead[cid] || 0)) total++;
  }
  return total;
}

function markRead(chatId) {
  let maxSeq = lastRead[chatId] || 0;
  for (const m of messages.values()) {
    if (chatOf(m) === chatId && m.seq > maxSeq) maxSeq = m.seq;
  }
  lastRead[chatId] = maxSeq;
  saveStorage(readKey(), lastRead);
}

function lastMessageOf(chatId) {
  let latest = null;
  for (const m of messages.values()) {
    if (chatOf(m) === chatId && (!latest || m.seq > latest.seq)) latest = m;
  }
  for (const { preview } of pending.values()) {
    if (chatOf(preview) === chatId && (!latest || preview.ts >= latest.ts)) latest = preview;
  }
  return latest;
}

function updateBackButton() {
  const others = totalUnreadExcept(currentChat);
  backBtn.textContent = others > 0 ? `← Chats (${others})` : '← Chats';
}

function renderEmptyHint() {
  if (rows.size === 0 && !log.querySelector('.empty-log')) {
    const hint = document.createElement('p');
    hint.className = 'empty-log';
    hint.textContent = 'No messages in this conversation yet. Say hello!';
    log.appendChild(hint);
  }
}

/** Render or update one message bubble inside #log if it belongs to currentChat. */
function show(m, state = '') {
  if (!currentChat || chatOf(m) !== currentChat) return;
  log.querySelector('.empty-log')?.remove();

  let row = rows.get(m.id);
  if (!row) {
    row = document.createElement('div');
    row.append(document.createElement('small'), document.createElement('span'), document.createElement('small'));
    rows.set(m.id, row);
    log.appendChild(row);
    log.scrollTop = log.scrollHeight;
  }
  row.className = 'msg' + (m.from === me ? ' mine' : '');
  row.dataset.delivery = state;
  const [header, body, delivery] = row.children;
  const who = m.from === me ? 'You' : m.from;
  const time = new Date(m.ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  header.textContent = `${who} · ${time}`;
  body.textContent = m.body;
  delivery.textContent = state;
}

function openChat(chatId) {
  currentChat = chatId;
  markRead(chatId);

  listScreen.hidden = true;
  chatScreen.hidden = false;
  chatTitleEl.textContent = chatLabel(chatId);
  chatSubEl.textContent = chatSubtitle(chatId);
  updateBackButton();

  rows.clear();
  log.replaceChildren();

  const historyForChat = [...messages.values()]
    .filter((m) => chatOf(m) === chatId)
    .sort((a, b) => a.seq - b.seq);

  for (const m of historyForChat) {
    const queued = pending.get(m.id);
    show(m, queued ? queued.error || 'Pending' : m.from === me ? '✓ Delivered' : '');
  }
  for (const item of pending.values()) {
    if (!messages.has(item.frame.id) && chatOf(item.preview) === chatId) {
      show(item.preview, item.error || 'Pending');
    }
  }
  renderEmptyHint();
  document.getElementById('text').focus();
}

function closeChat() {
  currentChat = null;
  chatScreen.hidden = true;
  listScreen.hidden = false;
  renderChatList();
  refreshDirectory();
}

backBtn.addEventListener('click', closeChat);

function makeChatRow({ chatId, avatar, title, subtitle, online = false }) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'chat-item';
  btn.addEventListener('click', () => openChat(chatId));

  const icon = document.createElement('div');
  icon.className = 'avatar' + (online ? ' online' : '');
  icon.textContent = avatar;

  const info = document.createElement('div');
  info.className = 'chat-meta';
  const nameEl = document.createElement('strong');
  nameEl.textContent = title;
  const previewEl = document.createElement('small');
  const latest = lastMessageOf(chatId);
  if (latest) {
    const prefix = latest.from === me ? 'You: ' : `${latest.from}: `;
    previewEl.textContent = prefix + latest.body;
  } else {
    previewEl.textContent = subtitle;
  }
  info.append(nameEl, previewEl);

  btn.append(icon, info);

  const unread = unreadCount(chatId);
  if (unread > 0) {
    const badge = document.createElement('span');
    badge.className = 'unread-badge';
    badge.textContent = unread;
    btn.appendChild(badge);
  }
  return btn;
}

function addSectionLabel(text) {
  const label = document.createElement('div');
  label.className = 'section-label';
  label.textContent = text;
  chatListEl.appendChild(label);
}

function renderChatList() {
  if (!me || currentChat) return;
  chatListEl.replaceChildren();

  // 1. Public room
  addSectionLabel('Public');
  chatListEl.appendChild(
    makeChatRow({
      chatId: 'all',
      avatar: 'All',
      title: 'Public Room',
      subtitle: 'Tap to message everyone',
    })
  );

  // 2. Groups
  addSectionLabel('Groups');
  const groupNames = [...knownGroups.keys()].sort();
  if (groupNames.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'list-hint';
    empty.textContent = 'No groups yet — tap "+ New Group" above.';
    chatListEl.appendChild(empty);
  } else {
    for (const g of groupNames) {
      const members = knownGroups.get(g) || [];
      chatListEl.appendChild(
        makeChatRow({
          chatId: `group:${g}`,
          avatar: '#',
          title: g,
          subtitle: members.length ? `Members: ${members.join(', ')}` : 'Group chat',
        })
      );
    }
  }

  // 3. Direct Messages (one entry per user)
  addSectionLabel('Direct Messages');
  const users = [...knownUsers].filter((u) => u && u !== me).sort();
  if (users.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'list-hint';
    empty.textContent = 'Other users will appear here once they join.';
    chatListEl.appendChild(empty);
  } else {
    for (const u of users) {
      const isOnline = onlineUsers.has(u);
      chatListEl.appendChild(
        makeChatRow({
          chatId: u,
          avatar: u[0].toUpperCase(),
          title: u,
          subtitle: isOnline ? 'Online · Tap to chat' : 'Tap to send a private message',
          online: isOnline,
        })
      );
    }
  }
}

// ===== 4. New Group Form (/api/groups) & Live Directory =====

const groupForm = document.getElementById('group-form');
const groupNameInput = document.getElementById('group-name');
const groupChipsEl = document.getElementById('group-chips');
const groupExtraInput = document.getElementById('group-extra');
const groupError = document.getElementById('group-error');

function renderGroupChips() {
  groupChipsEl.replaceChildren();
  const users = [...knownUsers].filter((u) => u && u !== me).sort();
  for (const u of users) {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'chip' + (selectedGroupMembers.has(u) ? ' selected' : '');
    chip.textContent = selectedGroupMembers.has(u) ? `✓ ${u}` : `+ ${u}`;
    chip.addEventListener('click', () => {
      if (selectedGroupMembers.has(u)) selectedGroupMembers.delete(u);
      else selectedGroupMembers.add(u);
      renderGroupChips();
    });
    groupChipsEl.appendChild(chip);
  }
}

document.getElementById('toggle-group-btn').addEventListener('click', () => {
  groupForm.hidden = !groupForm.hidden;
  groupError.hidden = true;
  if (!groupForm.hidden) {
    renderGroupChips();
    groupNameInput.focus();
  }
});

document.getElementById('cancel-group-btn').addEventListener('click', () => {
  groupForm.hidden = true;
  groupError.hidden = true;
});

groupForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  groupError.hidden = true;
  const name = groupNameInput.value.trim();
  const typed = groupExtraInput.value
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  const members = [...new Set([me, ...selectedGroupMembers, ...typed])];

  if (!name || name.includes(':')) {
    groupError.textContent = "Group name cannot be empty or contain ':'.";
    groupError.hidden = false;
    return;
  }
  if (members.length < 2) {
    groupError.textContent = 'Pick or type at least one other member.';
    groupError.hidden = false;
    return;
  }

  try {
    const resp = await fetch('/api/groups', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, members, ...(token ? { token } : { creator: me }) }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      groupError.textContent = data.detail || 'Could not create group.';
      groupError.hidden = false;
      return;
    }
    knownGroups.set(data.name, data.members);
    selectedGroupMembers.clear();
    groupNameInput.value = '';
    groupExtraInput.value = '';
    groupForm.hidden = true;
    openChat(data.to);
  } catch {
    groupError.textContent = 'Network error while creating group.';
    groupError.hidden = false;
  }
});

async function refreshDirectory() {
  if (!me) return;
  try {
    const [uResp, gResp] = await Promise.all([
      fetch('/api/users'),
      fetch(`/api/groups?${new URLSearchParams(token ? { token } : { user: me })}`),
    ]);
    if (uResp.ok) {
      const uData = await uResp.json();
      (uData.users || []).forEach((u) => u !== me && knownUsers.add(u));
      onlineUsers.clear();
      (uData.online || []).forEach((u) => onlineUsers.add(u));
    }
    if (gResp.ok) {
      const gData = await gResp.json();
      for (const g of gData) {
        knownGroups.set(g.name, g.members || []);
      }
    }
    if (currentChat) {
      chatSubEl.textContent = chatSubtitle(currentChat);
    } else {
      renderChatList();
      if (!groupForm.hidden) renderGroupChips();
    }
  } catch {
    // Offline; local cache continues working.
  }
}

// ===== 5. Message Storage & Transport (Protocol A & Protocol B) =====

function saveHistory() {
  if (!me) return;
  saveStorage(cacheKey(), { storeId, lastSeq, messages: [...messages.values()] });
}

function remember(m, updateUI = true) {
  messages.set(m.id, m);
  lastSeq = Math.max(lastSeq, m.seq);

  if (m.from && m.from !== me) knownUsers.add(m.from);
  if (m.to !== 'all' && !m.to.startsWith('group:') && m.to !== me) knownUsers.add(m.to);
  if (m.to.startsWith('group:')) {
    const gName = m.to.slice(6);
    if (!knownGroups.has(gName)) knownGroups.set(gName, []);
  }

  const cid = chatOf(m);
  if (currentChat === cid) {
    markRead(cid);
    const queued = pending.get(m.id);
    show(m, queued ? queued.error || 'Pending' : m.from === me ? '✓ Delivered' : '');
  } else if (updateUI) {
    if (currentChat) updateBackButton();
    else renderChatList();
  }
}

async function sendPending() {
  if (!ready || !me) return;

  if (activeProtocol === 'sse') {
    if (httpQueueRunning) return;
    httpQueueRunning = true;
    try {
      const items = [...pending.values()].sort((a, b) => a.preview.ts - b.preview.ts);
      for (const item of items) {
        if (!ready || activeProtocol !== 'sse') break;
        if (item.error || !pending.has(item.frame.id)) continue;
        await sendHTTP(item);
        if (pending.has(item.frame.id) && !item.error) break;
      }
    } finally {
      httpQueueRunning = false;
    }
    return;
  }

  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  for (const { frame, error } of pending.values()) {
    if (!error) ws.send(JSON.stringify(frame));
  }
}

async function sendHTTP(item) {
  const { frame, preview } = item;
  if (httpInFlight.has(frame.id)) return;
  httpInFlight.add(frame.id);
  try {
    const response = await sseTransport.send(frame, token, me);
    if (response.ack !== frame.id) throw new Error('Invalid acknowledgement');
    if (!pending.has(frame.id)) return;
    pending.delete(frame.id);
    localStorage.removeItem(pendingPrefix() + frame.id);
    show(messages.get(frame.id) || preview, '✓ Delivered');
  } catch (error) {
    if (!pending.has(frame.id)) return;
    if (error.status === 401) {
      logout('Session expired — please sign in again.');
    } else if (error.status >= 400 && error.status < 500 && error.status !== 408 && error.status !== 429) {
      item.error = error.message;
      saveStorage(pendingPrefix() + frame.id, item);
      show(preview, item.error);
    }
  } finally {
    httpInFlight.delete(frame.id);
  }
}

function resetStoreCache(newStoreId) {
  storeId = newStoreId;
  lastSeq = 0;
  lastRead = {};
  saveStorage(readKey(), lastRead);
  messages.clear();
  rows.clear();
  log.replaceChildren();
  for (const item of pending.values()) show(item.preview, item.error || 'Pending');
  renderEmptyHint();
  saveHistory();
}

function connectSSE() {
  if (authFailed || !me || sseTransport.source) return;
  setStatus('Connecting', 'wait');
  sseTransport.connect({
    token,
    username: me,
    lastSeq,
    storeId,
    onSession: (session) => {
      if (storeId !== session.store_id) {
        resetStoreCache(session.store_id);
        sseTransport.close();
        connectSSE();
      }
    },
    onMessage: (message) => {
      remember(message);
      saveHistory();
    },
    onReady: () => {
      ready = true;
      setStatus('Online', true);
      renderChatList();
      updateBackButton();
      sendPending();
    },
    onError: (closed) => {
      ready = false;
      setStatus('Offline', 'off');
      if (closed) {
        sseTransport.close();
        logout('Session expired — please sign in again.');
      }
    },
  });
}

function connect() {
  if (authFailed || !me) return;
  if (activeProtocol === 'sse') {
    connectSSE();
    return;
  }
  if (ws && ws.readyState < WebSocket.CLOSING) return;
  clearTimeout(reconnectTimer);
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const socket = new WebSocket(`${protocol}//${location.host}/ws`);
  ws = socket;
  setStatus('Connecting', 'wait');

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
        resetStoreCache(frame.store_id);
      }
      (frame.groups || []).forEach((g) => {
        if (!knownGroups.has(g)) knownGroups.set(g, []);
      });
      frame.body.forEach((m) => remember(m, false));
      for (const item of pending.values()) {
        show(messages.get(item.frame.id) || item.preview, item.error || 'Pending');
      }
      saveHistory();
      ready = true;
      setStatus('Online', true);
      renderChatList();
      updateBackButton();
      sendPending();
    } else if (frame.type === 'msg') {
      remember(frame);
      saveHistory();
    } else if (frame.type === 'ack') {
      const item = pending.get(frame.id);
      if (!item) return;
      pending.delete(frame.id);
      localStorage.removeItem(pendingPrefix() + frame.id);
      show(messages.get(frame.id) || item.preview, '✓ Delivered');
    } else if (frame.type === 'error') {
      const item = pending.get(frame.id);
      if (item) {
        item.error = frame.body;
        saveStorage(pendingPrefix() + frame.id, item);
        show(item.preview, item.error);
      } else if (frame.code === 'invalid_token') {
        logout('Session expired — please sign in again.');
      }
    }
  };
  socket.onclose = () => {
    if (socket !== ws) return;
    ready = false;
    if (authFailed || !me) return;
    setStatus('Offline', 'off');
    reconnectTimer = setTimeout(connect, 1000);
  };
}

function sendMessage(to, body) {
  const id = crypto.randomUUID?.() || `${me}-${Date.now()}-${Math.random()}`;
  const frame = { v: 1, type: 'msg', id, to, body };
  const item = { frame, preview: { ...frame, from: me, ts: Date.now() } };
  pending.set(id, item);
  saveStorage(pendingPrefix() + id, item);
  show(item.preview, 'Pending');
  sendPending();
}

function disconnectTransport() {
  ready = false;
  clearTimeout(reconnectTimer);
  if (ws) {
    const oldSocket = ws;
    ws = null;
    oldSocket.close();
  }
  sseTransport.close();
}

function startSession() {
  authFailed = false;
  currentChat = null;
  authScreen.hidden = true;
  chatScreen.hidden = true;
  listScreen.hidden = false;
  meBadge.textContent = `@${me}`;
  logoutBtn.hidden = false;

  messages.clear();
  pending.clear();
  rows.clear();
  knownUsers.clear();
  knownGroups.clear();
  log.replaceChildren();
  lastSeq = 0;
  storeId = undefined;
  lastRead = readStorage(readKey(), {});

  const cached = readStorage(cacheKey(), {});
  if (cached.storeId) {
    storeId = cached.storeId;
    (cached.messages || []).forEach((m) => remember(m, false));
  }
  for (const key of Object.keys(localStorage)) {
    if (!key.startsWith(pendingPrefix())) continue;
    const item = readStorage(key, null);
    if (!item?.frame || !item.preview) continue;
    pending.set(item.frame.id, item);
  }

  renderChatList();
  refreshDirectory();
  clearInterval(directoryTimer);
  directoryTimer = setInterval(refreshDirectory, 4000);
  connect();
}

document.getElementById('composer').onsubmit = (event) => {
  event.preventDefault();
  if (!currentChat) return;
  const text = document.getElementById('text');
  if (!text.value.trim()) return;
  sendMessage(currentChat, text.value);
  text.value = '';
};

protocolSelect.addEventListener('change', () => {
  const selected = protocolSelect.value;
  if (selected === activeProtocol) return;
  disconnectTransport();
  activeProtocol = selected;
  sessionStorage.setItem('chat:protocol', activeProtocol);
  if (me) {
    authFailed = false;
    setStatus('Connecting', 'wait');
    connect();
  }
});

window.addEventListener('online', () => me && connect());
window.addEventListener('offline', () => {
  disconnectTransport();
  setStatus('Offline', 'off');
});
window.addEventListener('pagehide', disconnectTransport);
window.addEventListener('pageshow', () => me && connect());

setInterval(sendPending, 2000);

if (me && token) {
  startSession();
}
