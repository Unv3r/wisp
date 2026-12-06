// Wisp browser viewer: signaling, WebRTC session and input forwarding.

const $ = (id) => document.getElementById(id);
const video = $('screen');

let ws = null;            // signaling socket
let pc = null;            // RTCPeerConnection to the agent
let dc = null;            // "input" data channel opened by the agent
let iceServers = [{ urls: ['stun:stun.l.google.com:19302'] }];
let remoteId = '';
let active = false;       // session is on screen and taking input
let statsTimer = null;

const pressedKeys = new Set();
const pressedButtons = new Set();

// ---------------------------------------------------------------- UI helpers

function setStatus(text, kind = '') {
  $('status').textContent = text;
  $('status').dataset.kind = kind;
}

function formatId(id) {
  return id.replace(/(\d{3})(?=\d)/g, '$1 ');
}

$('remote-id').addEventListener('input', (e) => {
  const digits = e.target.value.replace(/\D/g, '').slice(0, 9);
  e.target.value = formatId(digits);
});

function showSession() {
  if (active) return;
  active = true;
  $('connect-view').hidden = true;
  $('session-view').hidden = false;
  $('session-label').textContent = formatId(remoteId);
  video.focus();
  statsTimer = setInterval(updateStats, 1000);
}

function endSession(reason = '', kind = '') {
  releaseAll();
  if (keyboardOpen) setKeyboard(false);
  active = false;
  clearInterval(statsTimer);
  $('stats').textContent = '';
  if (dc) dc.close();
  if (pc) pc.close();
  dc = pc = null;
  video.srcObject = null;
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  $('session-view').hidden = true;
  $('connect-view').hidden = false;
  $('connect-btn').disabled = false;
  setStatus(reason, kind);
}

// ---------------------------------------------------------------- signaling

function signal(payload) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(payload));
}

function openSocket() {
  return new Promise((resolve, reject) => {
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    const sock = new WebSocket(`${scheme}://${location.host}/ws`);
    sock.onopen = () => resolve(sock);
    sock.onerror = () => reject(new Error('Could not reach the Wisp server.'));
    sock.onmessage = (ev) => onSignal(JSON.parse(ev.data)).catch((err) => {
      console.error(err);
      endSession('Could not start the session: ' + err.message, 'error');
    });
    sock.onclose = () => {
      if (ws !== sock) return;
      ws = null;
      // An established peer-to-peer session survives losing the server.
      if (!pc) { $('connect-btn').disabled = false; }
    };
  });
}

async function onSignal(msg) {
  switch (msg.type) {
    case 'hello':
      if (Array.isArray(msg.iceServers) && msg.iceServers.length) iceServers = msg.iceServers;
      break;
    case 'error':
      setStatus(msg.message, 'error');
      $('connect-btn').disabled = false;
      break;
    case 'auth':
      if (msg.ok) {
        setStatus('Password accepted. Starting session…');
      } else {
        setStatus('Wrong password.', 'error');
        $('connect-btn').disabled = false;
      }
      break;
    case 'offer':
      await acceptOffer(msg.sdp);
      break;
    case 'bye':
      if (pc || active) endSession('The session was ended by the remote computer.');
      break;
  }
}

$('connect-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  remoteId = $('remote-id').value.replace(/\D/g, '');
  const password = $('password').value.trim();
  if (remoteId.length !== 9) return setStatus('The ID has 9 digits.', 'error');
  if (!password) return setStatus('Enter the password shown on the remote computer.', 'error');

  $('connect-btn').disabled = true;
  setStatus('Connecting…');
  try {
    if (!ws || ws.readyState !== WebSocket.OPEN) ws = await openSocket();
    signal({ type: 'connect', id: remoteId, password });
  } catch (err) {
    setStatus(err.message, 'error');
    $('connect-btn').disabled = false;
  }
});

// ---------------------------------------------------------------- WebRTC

function waitForIceGathering(conn, timeoutMs = 3000) {
  return new Promise((resolve) => {
    if (conn.iceGatheringState === 'complete') return resolve();
    const timer = setTimeout(resolve, timeoutMs);
    conn.addEventListener('icegatheringstatechange', () => {
      if (conn.iceGatheringState === 'complete') { clearTimeout(timer); resolve(); }
    });
  });
}

async function acceptOffer(sdp) {
  if (pc) pc.close();
  const conn = new RTCPeerConnection({ iceServers });
  pc = conn;

  conn.ontrack = (ev) => {
    video.srcObject = ev.streams[0] || new MediaStream([ev.track]);
  };
  conn.ondatachannel = (ev) => { dc = ev.channel; };
  conn.onconnectionstatechange = () => {
    if (pc !== conn) return;
    switch (conn.connectionState) {
      case 'connected':
        showSession();
        break;
      case 'failed':
        signal({ type: 'bye' });
        endSession('Could not connect directly to that computer. A TURN relay server may be needed.', 'error');
        break;
      case 'closed':
        endSession('Session closed.');
        break;
    }
  };

  await conn.setRemoteDescription({ type: 'offer', sdp });
  await conn.setLocalDescription(await conn.createAnswer());
  // The agent does not use trickle ICE, so send the answer with all candidates.
  await waitForIceGathering(conn);
  signal({ type: 'answer', sdp: conn.localDescription.sdp });
}

$('disconnect-btn').addEventListener('click', () => {
  signal({ type: 'bye' });
  endSession('Disconnected.');
});

$('fullscreen-btn').addEventListener('click', async () => {
  if (document.fullscreenElement) return document.exitFullscreen();
  await $('session-view').requestFullscreen();
  // Lets shortcuts such as Alt+Tab and the Windows key reach the remote computer (Chromium only).
  try { await navigator.keyboard?.lock(); } catch { /* not supported */ }
  video.focus();
});

// ---------------------------------------------------------------- stats

let lastBytes = 0;
let lastTime = 0;

async function updateStats() {
  if (!pc) return;
  const report = await pc.getStats();
  let inbound, pair, local;
  report.forEach((s) => {
    if (s.type === 'inbound-rtp' && s.kind === 'video') inbound = s;
    if (s.type === 'candidate-pair' && s.state === 'succeeded' && s.nominated) pair = s;
  });
  if (pair) local = report.get(pair.localCandidateId);

  const parts = [];
  if (inbound) {
    if (inbound.frameWidth) parts.push(`${inbound.frameWidth}×${inbound.frameHeight}`);
    if (inbound.framesPerSecond != null) parts.push(`${Math.round(inbound.framesPerSecond)} fps`);
    const now = inbound.timestamp;
    if (lastTime && now > lastTime) {
      const mbps = ((inbound.bytesReceived - lastBytes) * 8) / ((now - lastTime) / 1000) / 1e6;
      parts.push(`${mbps.toFixed(1)} Mbps`);
    }
    lastBytes = inbound.bytesReceived;
    lastTime = now;
  }
  if (pair?.currentRoundTripTime != null) parts.push(`${Math.round(pair.currentRoundTripTime * 1000)} ms`);
  if (local) parts.push(local.candidateType === 'relay' ? 'relayed' : 'direct');
  $('stats').textContent = parts.join(' · ');
}

// ---------------------------------------------------------------- input

function send(event) {
  if (active && dc && dc.readyState === 'open') dc.send(JSON.stringify(event));
}

// Maps a mouse event to 0..1 coordinates on the remote screen, accounting for
// the letterboxing that object-fit: contain adds around the video.
function remotePoint(e) {
  const rect = video.getBoundingClientRect();
  const vw = video.videoWidth;
  const vh = video.videoHeight;
  if (!vw || !vh) return null;
  const scale = Math.min(rect.width / vw, rect.height / vh);
  const w = vw * scale;
  const h = vh * scale;
  const x = (e.clientX - rect.left - (rect.width - w) / 2) / w;
  const y = (e.clientY - rect.top - (rect.height - h) / 2) / h;
  if (x < 0 || x > 1 || y < 0 || y > 1) return null;
  return { x: Math.round(x * 1e5) / 1e5, y: Math.round(y * 1e5) / 1e5 };
}

let queuedMove = null;
video.addEventListener('mousemove', (e) => {
  const p = remotePoint(e);
  if (!p) return;
  if (!queuedMove) requestAnimationFrame(() => { send({ t: 'mm', ...queuedMove }); queuedMove = null; });
  queuedMove = p;
});

video.addEventListener('mousedown', (e) => {
  const p = remotePoint(e);
  if (!p) return;
  e.preventDefault();
  if (!keyboardOpen) video.focus();  // keep the phone keyboard up while tapping
  pressedButtons.add(e.button);
  send({ t: 'md', b: e.button, ...p });
});

window.addEventListener('mouseup', (e) => {
  if (!pressedButtons.delete(e.button)) return;
  send({ t: 'mu', b: e.button });
});

video.addEventListener('wheel', (e) => {
  e.preventDefault();
  const unit = e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? 800 : 1;  // lines / pages -> pixels
  send({ t: 'wh', dx: Math.round(e.deltaX * unit), dy: Math.round(e.deltaY * unit) });
}, { passive: false });

video.addEventListener('contextmenu', (e) => e.preventDefault());

window.addEventListener('keydown', (e) => {
  if (!active || !e.code) return;
  e.preventDefault();
  pressedKeys.add(e.code);
  send({ t: 'kd', c: e.code });
});

window.addEventListener('keyup', (e) => {
  if (!active || !e.code) return;
  e.preventDefault();
  pressedKeys.delete(e.code);
  send({ t: 'ku', c: e.code });
});

// Never leave a key or button stuck down on the remote computer.
function releaseAll() {
  pressedKeys.forEach((c) => send({ t: 'ku', c }));
  pressedButtons.forEach((b) => send({ t: 'mu', b }));
  pressedKeys.clear();
  pressedButtons.clear();
  releaseModifiers();
}

// ---------------------------------------------------------------- phone keyboard
//
// Phone keyboards do not report physical keys (KeyboardEvent.code is empty and
// words are composed with autocorrect), so instead we watch a hidden textarea
// and forward whatever changed in it: deleted characters become Backspace,
// new characters are typed on the remote computer as Unicode text.

const kbd = $('kbd-input');
const keybar = $('keybar');
const kbdButton = $('keyboard-btn');
const PAD = '    ';  // leading filler so Backspace always has something to delete
let keyboardOpen = false;
let composing = false;
let kbdValue = PAD;
const heldModifiers = new Set();

function resetKbd() {
  kbd.value = kbdValue = PAD;
  kbd.setSelectionRange(PAD.length, PAD.length);
}

function setKeyboard(open) {
  keyboardOpen = open;
  keybar.hidden = !open;
  kbdButton.setAttribute('aria-pressed', String(open));
  if (open) {
    resetKbd();
    kbd.focus();
  } else {
    kbd.blur();
    releaseModifiers();
  }
}

function releaseModifiers() {
  heldModifiers.forEach((c) => send({ t: 'ku', c }));
  heldModifiers.clear();
  keybar.querySelectorAll('[data-mod]').forEach((b) => b.classList.remove('on'));
}

function tapKey(code) {
  send({ t: 'kd', c: code });
  send({ t: 'ku', c: code });
  releaseModifiers();
}

function sendText(text) {
  // With Ctrl/Alt/Win held, send real keys so shortcuts like Ctrl+C work.
  if (heldModifiers.size && text.length === 1) {
    const ch = text.toUpperCase();
    if (/[A-Z]/.test(ch)) return tapKey('Key' + ch);
    if (/[0-9]/.test(ch)) return tapKey('Digit' + ch);
    if (ch === ' ') return tapKey('Space');
  }
  send({ t: 'text', s: text });
  releaseModifiers();
}

kbdButton.addEventListener('click', () => setKeyboard(!keyboardOpen));
// Keep focus (and the phone keyboard) on the textarea when the toolbar buttons are tapped.
for (const el of [kbdButton, keybar]) el.addEventListener('mousedown', (e) => e.preventDefault());

kbd.addEventListener('compositionstart', () => { composing = true; });
kbd.addEventListener('compositionend', () => { composing = false; });

kbd.addEventListener('input', () => {
  const now = kbd.value;
  let same = 0;
  const limit = Math.min(now.length, kbdValue.length);
  while (same < limit && now[same] === kbdValue[same]) same++;
  const deleted = kbdValue.length - same;
  const added = now.slice(same);
  kbdValue = now;

  for (let i = 0; i < deleted; i++) tapKey('Backspace');
  if (added) sendText(added);
  if (!composing && (now.length < PAD.length || now.length > 200 || added.includes('\n'))) resetKbd();
});

kbd.addEventListener('blur', () => {
  // The user closed the phone keyboard with its own button.
  if (keyboardOpen && document.activeElement !== kbd) setTimeout(() => {
    if (document.activeElement !== kbd) setKeyboard(false);
  }, 300);
});

keybar.addEventListener('click', (e) => {
  const button = e.target.closest('button');
  if (!button) return;
  const mod = button.dataset.mod;
  if (mod) {
    if (heldModifiers.delete(mod)) {
      send({ t: 'ku', c: mod });
      button.classList.remove('on');
    } else {
      heldModifiers.add(mod);
      send({ t: 'kd', c: mod });
      button.classList.add('on');
    }
  } else if (button.dataset.key) {
    tapKey(button.dataset.key);
  }
  if (keyboardOpen) kbd.focus();
});
window.addEventListener('blur', releaseAll);
document.addEventListener('visibilitychange', () => { if (document.hidden) releaseAll(); });
