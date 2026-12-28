"use strict";
const $ = s => document.querySelector(s), $$ = s => Array.from(document.querySelectorAll(s));
const icons = {
  box: 'M4 7 12 3l8 4v10l-8 4-8-4ZM4 7l8 4 8-4m-8 4v10',
  cube: 'M3 7 12 2l9 5v10l-9 5-9-5ZM3 7l9 5 9-5m-9 5v10M7 5l9 5',
  chip: 'M5 5h14v14H5ZM9 9h6v6H9ZM8 2v3m8-3v3M8 19v3m8-3v3M2 8h3m-3 8h3m14-8h3m-3 8h3',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM9 9a3 3 0 1 1 5 2c-1 1-2 1-2 3m0 3v.1',
  power: 'M12 2v10M6 5a9 9 0 1 0 12 0',
  sliders: 'M3 7h4m4 0h10M3 17h10m4 0h4M7 7a2 2 0 1 1 4 0 2 2 0 1 1-4 0m6 10a2 2 0 1 1 4 0 2 2 0 1 1-4 0',
  close: 'M5 5l14 14M5 19 19 5',
};
const icon = n => '<svg class="ico" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="' + icons[n] + '"/></svg>';
$$('[data-ico]').forEach(el => el.innerHTML = icon(el.dataset.ico));

const SIDES = { left: "左臂", right: "右臂" };
const state = {
  arms: {},
  live: false,
  remote: false, lost: false, ports: {}, camera: {}, base: {},
  connected: [],
  config: {},
  presets: ["准备位", "下使能位", "初始位"],
  mountCorrected: false,
  view: "iso",
  target: "left",
  distMm: 10,
  degStep: 5,
  speed: 5,
  limits: [],
  undoCount: 0,
};
const historyLog = [];
const replies = [];
let waiting = false, stopPending = false;

const safe = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const fmt = (v, d = 1) => Number(v).toFixed(d);
const post = o => window.webkit.messageHandlers.nero.postMessage(o);

function setPressed(selector, attr, val) {
  $$(selector).forEach(b => b.setAttribute('aria-pressed', String(b.dataset[attr] === String(val))));
}

function setReceipt(level, badge, text) {
  const el = $('#receipt');
  el.className = 'receipt ' + level;
  $('#receiptBadge').textContent = badge;
  $('#receiptText').textContent = text;
  $('#receiptText').title = text;
}

function addLog(text, isErr = false) {
  const t = new Date().toTimeString().slice(0, 8);
  historyLog.unshift({ t, tag: isErr ? '错误' : (state.live ? '真机' : '离线'), text, isErr });
  historyLog.splice(100);
}

// Responses arrive in order; unsolicited telemetry has its own push flag.
// Never queue jogs. A stop can follow a busy command without losing either reply.
function request(req) {
  const stop = req.kind === 'stop';
  if (stop) cancelPress();
  if (stopPending || (waiting && !stop)) return Promise.resolve({ error: '上一条指令执行中' });
  if (stop) stopPending = true;
  waiting = true;
  if (!req.hold && !['view', 'start'].includes(req.kind)) {
    const login = req.kind === 'mode' && req.mode === 'orin';
    setReceipt('busy', '执行中', login ? '正在通过 SSH 登录 j-agx.local…' : stop ? '请求停止运动…' : '正在处理指令…');
  }
  return new Promise(resolve => {
    replies.push(result => { if (stop) stopPending = false; resolve(result); });
    post(req);
  });
}

function showModal(title, html) {
  cancelPress();
  $('#modalTitle').textContent = title;
  $('#inside').innerHTML = html;
  $('#modal').showModal();
  $('#closeModal').focus();
}
$('#closeModal').onclick = () => $('#modal').close();

function updateHeader() {
  setPressed('#mode button', 'mode', state.remote ? 'orin' : state.live ? 'live' : 'sim');
  $('#usb').hidden = !state.live;
  $('#usb').disabled = state.lost;
  $('#usb').lastChild.textContent = state.remote ? 'Orin 设备' : '连接设备';
  $('#usb').title = state.remote ? '机械臂、底盘状态与相机' : '扫描并绑定 gs_usb 适配器';
  $('#source').textContent = state.remote ? (state.lost ? 'Orin 已断开' : 'Orin · SSH') : state.live ? '真机实时' : '离线模型';
  const pill = $('#connPill');
  if (!state.live) {
    pill.className = 'pill';
    pill.textContent = '离线演练';
  } else if (state.connected.length) {
    pill.className = 'pill live';
    const info = state.connected.map(s => {
      const a = state.arms[s];
      return SIDES[s] + (a && a.rx_hz ? ' ' + a.rx_hz + 'Hz' : '');
    }).join(' / ');
    pill.textContent = (state.remote ? 'Orin · ' : '真机 · ') + info;
  } else {
    pill.className = 'pill warn';
    pill.textContent = state.lost ? 'Orin 已断开' : state.remote ? 'Orin 在线 · 双臂未连接' : '真机未连接';
  }
}

const PANELS = {};
const wrists = {};

function renderWrist(side) {
  const w = wrists[side], cam = state.camera;
  const serial = cam.bindings?.[side];
  w.panel.classList.toggle('withWrist', state.remote);
  w.root.hidden = !state.remote;
  const rows = (cam.frames || []).filter(f => f.side === side && serial && f.serial === serial);
  const frame = state.remote && !state.lost && cam.active && !cam.error && rows.length === 1 ? rows[0] : null;
  const zoom = $('#modal').open && $('#wristZoom')?.dataset.side === side ? $('#wristZoom') : null;
  const key = frame ? [serial,frame.depth_time,frame.color_time].join('-') : '';
  if (key !== w.key) {
    clearTimeout(w.timer);
    w.key = key;
    w.stale = false;
    if (key) w.timer = setTimeout(() => { w.stale = true; renderWrist(side); }, 1700);
  }
  const visible = !!frame && !w.stale;
  const mode = w.feed === 'color' ? '彩色' : '深度';
  const reason = state.lost ? 'Orin 已断开' : cam.error || (!serial ? '未绑定' :
    !cam.active ? '预览已关闭' : cam.starting && !w.stale ? '等待画面…' : '画面中断');
  const status = w.root.querySelector('[data-wrist-state]');
  status.textContent = visible ? '腕摄在线' : '腕摄离线';
  status.classList.toggle('online', visible);
  w.root.querySelector('[data-wrist-serial]').textContent = serial || '—';
  w.button.disabled = !visible;
  w.button.title = visible ? '放大' + SIDES[side] + '腕摄 · ' + mode : reason;
  w.empty.hidden = visible;
  w.empty.textContent = visible ? '' : reason;
  if (zoom) {
    $('#modalTitle').textContent = SIDES[side] + '腕摄 · ' + mode + ' · ' + (serial || '—');
    zoom.querySelector('p').textContent = visible ? '' : reason;
  }
  for (const img of [w.img, zoom?.querySelector('img')]) {
    if (!img) continue;
    img.hidden = !visible;
    if (!visible) {
      img.removeAttribute('src');
      delete img.dataset.frame;
    } else if (img.dataset.frame !== key + w.feed) {
      img.dataset.frame = key + w.feed;
      img.alt = SIDES[side] + '腕摄' + mode;
      img.src = 'data:image/jpeg;base64,' + frame[w.feed];
    }
  }
  for (const control of [w.root, zoom]) {
    control?.querySelectorAll('[data-feed]').forEach(b =>
      b.setAttribute('aria-pressed', String(b.dataset.feed === w.feed)));
  }
}

function buildWrist(panel, side) {
  const root = panel.querySelector('.wrist');
  const w = wrists[side] = {panel, root, feed:'color', key:'', img:root.querySelector('img'),
    button:root.querySelector('.wristImage'), empty:root.querySelector('[data-empty]')};
  const wire = el => {
    el.querySelector('.wristModes').setAttribute('aria-label', SIDES[side] + '腕摄画面');
    el.querySelectorAll('[data-feed]').forEach(b => b.onclick = () => {
      w.feed = b.dataset.feed;
      renderWrist(side);
    });
  };
  wire(root);
  w.button.onclick = () => {
    showModal('腕摄', '<div id="wristZoom" data-side="' + side + '"><img alt=""><p></p>' +
      root.querySelector('.wristModes').outerHTML + '</div>');
    wire($('#wristZoom'));
    renderWrist(side);
  };
}
const linked = () => ['both', 'mirror'].includes(state.target);
const targetFor = side => linked() ? state.target : side;
const HOLD_MS = 300, PERIOD_MS = 120;
let press = null, holdSerial = 0;

function cancelPress() {
  const p = press;
  if (!p) return;
  press = null;
  clearTimeout(p.timer);
  p.el.classList.remove('holding');
  if (p.el.hasPointerCapture(p.pointer)) p.el.releasePointerCapture(p.pointer);
}

function inside(el, e) {
  const r = el.getBoundingClientRect();
  return e.clientX >= r.left && e.clientX < r.right && e.clientY >= r.top && e.clientY < r.bottom;
}

// One bounded command per acknowledged tick, with no backend repeating timer.
// A delayed reply cannot restart a released or superseded pointer.
function bindJog(el, send) {
  el.addEventListener('contextmenu', e => e.preventDefault());
  el.addEventListener('pointerdown', e => {
    if (!e.isPrimary || e.button !== 0 || waiting || press || el.disabled) return;
    e.preventDefault();
    if (e.isTrusted) el.setPointerCapture(e.pointerId);
    const p = { el, pointer: e.pointerId, id: ++holdSerial, start: e.timeStamp, sustained: false };
    press = p;
    el.classList.add('holding');
    const tick = async () => {
      if (press !== p) return;
      if (waiting || document.hidden || el.disabled || $('#modal').open) return cancelPress();
      p.sustained = true;
      const started = performance.now();
      const reply = await send(p.id);
      if (press !== p) return;
      if (!reply || reply.error || reply.endHold) return cancelPress();
      p.timer = setTimeout(tick, Math.max(16, PERIOD_MS - (performance.now() - started)));
    };
    p.timer = setTimeout(tick, HOLD_MS);
  });
  el.addEventListener('pointerup', e => {
    if (!press || press.el !== el || press.pointer !== e.pointerId) return;
    const single = !press.sustained && e.timeStamp - press.start < HOLD_MS && inside(el, e) && !el.disabled;
    cancelPress();
    if (single) send(0);
  });
  // Keyboard and accessibility activation have no pointer sequence.
  el.onclick = e => { if (e.detail === 0 && !press && !waiting) send(0); };
}
window.addEventListener('pointermove', e => {
  if (press && e.pointerId === press.pointer && (!(e.buttons & 1) || !inside(press.el, e))) cancelPress();
}, true);
for (const type of ['lostpointercapture', 'pointercancel', 'pointerup']) {
  window.addEventListener(type, e => {
    if (press && e.pointerId === press.pointer) cancelPress();
  });
}
window.addEventListener('pointerdown', e => { if (press && e.target !== press.el) cancelPress(); }, true);
window.addEventListener('blur', cancelPress);
window.addEventListener('pagehide', cancelPress);
document.addEventListener('visibilitychange', cancelPress);
window.cancelNeroPress = cancelPress;

function selectTarget(target) {
  cancelPress();
  state.target = target;
  renderAll();
}
function armRequest(side, payload) {
  if (!linked() && side !== state.target) {
    state.target = side;
    updateButtons();
  }
  return request({ ...payload, source: side, target: targetFor(side), percent: state.speed });
}
function doPreset(side, name) {
  return armRequest(side, {kind: 'preset', action: 'go', name});
}
function customPresets(side) {
  const names = state.presets.filter(n => !['准备位','初始位','下使能位'].includes(n));
  const scope = linked() ? '双臂' : SIDES[side];
  showModal(scope + ' · 自定义预设',
    '<div class="customList">' + names.map((n,i) => '<button data-custom-index="' + i + '">' + safe(n) + '</button>').join('') +
    '<button class="primary" id="savePresetBtn">＋ 保存当前双臂姿态</button></div>');
  $$('[data-custom-index]').forEach(b => b.onclick = () => {
    $('#modal').close();
    doPreset(side, names[+b.dataset.customIndex]);
  });
  $('#savePresetBtn').onclick = openSavePreset;
}
function gripperCommand(side, action) {
  const panel = PANELS[side];
  const width = panel.querySelector('[data-width]'), force = panel.querySelector('[data-force]');
  let args = action;
  if (['open','close','width'].includes(action)) {
    if ((action === 'width' && !width.reportValidity()) || !force.reportValidity()) return;
    args = (action === 'width' ? '--width-mm ' + width.value : action) + ' --force-n ' + force.value;
  }
  return request({kind: 'command', side, direct: true, line: 'nero_gripper_ctrl.py --arm ' + side + ' ' + args});
}

function buildArm(side) {
  const panel = PANELS[side] = $('[data-side="' + side + '"]');
  panel.append($('#armTemplate').content.cloneNode(true));
  const find = s => panel.querySelector(s);
  buildWrist(panel, side);
  find('[data-name]').textContent = SIDES[side];
  find('[data-pick]').onclick = () => selectTarget(side);
  find('[data-detail]').onclick = () => openArmDetail(side);
  find('[data-custom]').onclick = () => customPresets(side);
  const pose = find('.poseRows');
  const translations = [['X', '左', '右'], ['Y', '后', '前'], ['Z', '下', '上']];
  for (let i = 0; i < 3; i++) {
    for (const angular of [false, true]) {
      const [name, minus, plus] = angular ? [['Roll','−','+'],['Pitch','−','+'],['Yaw','−','+']][i] : translations[i];
      const cell = document.createElement('div');
      cell.className = 'axisStep' + (angular ? ' angular' : '');
      const index = angular ? i + 3 : i;
      cell.innerHTML = '<b>' + name + '</b><button>' + minus + '</button><output data-coordinate="' + index + '">—</output><button>' + plus + '</button>';
      cell.querySelectorAll('button').forEach((b, j) => {
        const sign = j ? 1 : -1;
        b.dataset.act = (angular ? 'rpy ' : 'xyz ') + i + ' ' + sign;
        b.title = SIDES[side] + ' ' + name + (sign === 1 ? '+' : '−') + (angular ? '' : ' 向' + b.textContent);
        b.setAttribute('aria-label', b.title);
        b.onclick = () => armRequest(side, angular ?
          {kind:'nudge_rpy', axis:i, sign, step_deg:state.degStep} :
          {kind:'nudge_xyz', axis:i, sign, step_mm:state.distMm});
      });
      pose.append(cell);
    }
  }
  for (let joint = 1; joint <= 7; joint++) {
    const row = document.createElement('div');
    row.className = 'jointRow';
    row.dataset.joint = joint;
    row.innerHTML = '<b>J' + joint + '</b><button data-jjog="-1">−</button>' +
      '<div class="jointMeter"><i></i></div><output>—</output><button data-jjog="1">+</button>';
    row.querySelectorAll('button').forEach(b => {
      const sign = +b.dataset.jjog;
      b.title = SIDES[side] + ' J' + joint + (sign > 0 ? ' 增加' : ' 减小') + '，长按连续微调';
      b.setAttribute('aria-label', b.title);
      bindJog(b, hold => armRequest(side, {kind:'nudge_joint', joint, sign, hold, step_deg:hold ? 0.5 : state.degStep}));
    });
    find('.jointRows').append(row);
  }
  panel.querySelectorAll('[data-grip]').forEach(b => b.onclick = () => gripperCommand(side, b.dataset.grip));
  panel.querySelectorAll('[data-grip-jog]').forEach(b => {
    b.title = SIDES[side] + '夹爪 · 单击 1 mm，长按连续调节';
    bindJog(b, hold => {
      const force = find('[data-force]');
      if (!force.reportValidity()) return;
      return request({kind:'nudge_gripper', side, sign:+b.dataset.gripJog, force_n:force.valueAsNumber, hold});
    });
  });
  panel.querySelectorAll('[data-preset]').forEach(b => b.onclick = () => doPreset(side, b.dataset.preset));
}
Object.keys(SIDES).forEach(buildArm);

function renderArms() {
  for (const [side, panel] of Object.entries(PANELS)) {
    renderWrist(side);
    const d = state.arms[side], health = panel.querySelector('.health');
    const enabled = d && d.bits.reduce((a,b) => a + b, 0);
    const warning = d && (d.feedback_warning || d.joints_stale || d.code.slice(2,4) !== '00');
    health.className = 'health ' + (!d ? 'off' : warning ? 'warn' : '');
    health.textContent = d ? (d.joints_stale ? '反馈过期' : d.feedback_warning ? '反馈越界' : d.state) + ' · ' + enabled + '/7' : '未连接';
    health.title = d ? d.detail + ' · 雅可比秩 ' + d.rank + '/6' : '未连接';
    panel.querySelector('[data-pick]').setAttribute('aria-pressed', String(state.target === side));
    panel.querySelector('[data-scope]').textContent = (linked() ? '双臂' : SIDES[side]) + '预设位';
    panel.querySelectorAll('[data-coordinate]').forEach(el => {
      el.textContent = d ? fmt(d.pose[+el.dataset.coordinate]) : '—';
    });
    panel.querySelectorAll('.jointRow').forEach((row,i) => {
      row.querySelector('output').textContent = d ? fmt(d.q[i],2) + '°' : '—';
      const [lo,hi] = state.limits[i] || [-180,180];
      const meter = row.querySelector('.jointMeter');
      meter.hidden = !d;
      if (d) meter.style.setProperty('--q', Math.max(0,Math.min(100,(d.q[i]-lo)*100/(hi-lo))) + '%');
    });
    const g = d?.gripper, el = panel.querySelector('[data-grip-readout]');
    el.textContent = !g ? '暂无反馈' : d.gripper_stale ? '反馈过期' :
      (g.mode === 'width' ? fmt(g.value*1000) + ' mm' : fmt(g.value) + '°') +
      ' · ' + (g.fault_bits ? '故障' : !g.enabled ? '已失能' : fmt(g.force,2) + ' N');
    const linkedMissing = linked() && !(state.arms.left && state.arms.right);
    panel.querySelectorAll('[data-act], [data-jjog], [data-preset], [data-custom]').forEach(b => b.disabled = !d || linkedMissing);
    panel.querySelectorAll('[data-grip], [data-grip-jog]').forEach(b => b.disabled = !d);
  }
}
function updateButtons() {
  setPressed('#targets button', 'target', linked() ? state.target : 'single');
  $('#scope').textContent = linked() ? '位置、关节和预设联动 · 夹爪独立' :
    '独立控制 · 键盘 ' + SIDES[state.target] + ' · WASD / QE';
  setPressed('#distSteps button', 'dist', state.distMm);
  setPressed('#degSteps button', 'deg', state.degStep);
  setPressed('#speedBtns button', 'speed', state.speed);
  setPressed('.views button', 'view', state.view);
  $$('.axis [data-axes]').forEach(g => g.toggleAttribute('hidden', g.dataset.axes !== state.view));
  $('#undoBtn').disabled = state.undoCount <= 0;
}

function renderAll() {
  updateHeader();
  renderArms();
  updateButtons();
}


window.receive = r => {
  state.arms = r.arms || {};
  state.live = !!r.live;
  state.remote = !!r.remote;
  state.lost = !!r.lost;
  state.base = r.base || {};
  state.camera = r.camera || {};
  if (r.ports || !r.remote || r.lost) state.ports = r.ports || {};
  if (r.lost || r.error) cancelPress();
  state.connected = r.connected || [];
  state.view = r.view || 'iso';
  state.mountCorrected = !!r.mount_corrected;
  if (r.limits) state.limits = r.limits;
  if (r.config) state.config = r.config;
  if (r.presets) state.presets = r.presets;
  if (r.version) $('#buildVer').textContent = 'v' + r.version;
  if (r.updated) $('#buildTime').textContent = r.updated;
  if (typeof r.undoCount === 'number') state.undoCount = r.undoCount;

  if ('image' in r) {
    $('#model').hidden = !r.image;
    $('#empty').hidden = !!r.image;
    if (r.image) $('#model').src = 'data:image/png;base64,' + r.image;
  }
  if ('imageTop' in r) {
    $('#modelTop').hidden = !r.imageTop;
    if (r.imageTop) $('#modelTop').src = 'data:image/png;base64,' + r.imageTop;
  }
  if ('imageFront' in r) {
    $('#modelFront').hidden = !r.imageFront;
    if (r.imageFront) $('#modelFront').src = 'data:image/png;base64,' + r.imageFront;
  }

  if ($('#modal').open && $('#orinPanel')) refreshOrin(r);
  if (r.push) {
    if (r.error) {
      setReceipt('error', '连接异常', r.error);
      addLog(r.error, true);
    }
    updateHeader();
    renderArms();
    return;
  }

  const resolve = replies.shift();
  waiting = replies.length > 0;
  if (r.error) {
    const isWarn = /限位|逆解|行程|未连接|撤销/.test(r.error);
    setReceipt(isWarn ? 'warn' : 'error', isWarn ? '已拦截' : '错误', r.error);
    addLog(r.error, true);
  } else if (r.message) {
    setReceipt('ok', '就绪', r.message);
    addLog(r.message, false);
  }
  renderAll();
  if (resolve) resolve(r);
};

$$('#targets button').forEach(b => b.onclick = () => selectTarget(b.dataset.target === 'single' ? 'left' : b.dataset.target));
$$('#distSteps button').forEach(b => b.onclick = () => { state.distMm = +b.dataset.dist; updateButtons(); });
$$('#degSteps button').forEach(b => b.onclick = () => { state.degStep = +b.dataset.deg; updateButtons(); });
$$('#speedBtns button').forEach(b => b.onclick = () => { state.speed = +b.dataset.speed; updateButtons(); });
$$('.views button').forEach(b => b.onclick = () => request({ kind: 'view', view: b.dataset.view }));
$$('#mode button').forEach(b => b.onclick = () => {
  const m = b.dataset.mode;
  if (!state.lost && m === (state.remote ? 'orin' : state.live ? 'live' : 'sim')) return;
  cancelPress();
  request({ kind: 'mode', mode: m }).then(r => {
    if (m === 'orin' && r.remote && !r.error) openOrin(r);
  });
});

$('#stopBtn').onclick = () => request({kind:'stop'});
$('#undoBtn').onclick = () => request({kind:'undo', percent:state.speed});
function openArmDetail(side) {
  const d = state.arms[side];
  if (!d) { showModal(SIDES[side] + ' · 未连接', '<p class="muted">请先在真机模式点右上角「连接设备」。</p>'); return; }
  const rows = d.q.map((v, i) => '<tr><th>J' + (i + 1) + '</th><td class="mono">' + fmt(v, 3) + '°</td><td class="mono">' + (d.bits[i] ? '已使能' : '失能') + '</td></tr>').join('');
  showModal(SIDES[side] + ' · 关节与法兰详情（机身坐标系）',
    '<div class="modalBox"><p><b>状态：</b>' + safe(d.detail) + '</p>' +
    '<p class="mono" style="margin-top:6px">XYZ: ' + d.pose.slice(0, 3).map(v => fmt(v, 2)).join(', ') + ' mm<br>RPY: ' + d.pose.slice(3).map(v => fmt(v, 2)).join(', ') + ' °</p>' +
    '<p class="muted" style="margin-top:6px">序列号 ' + safe(d.serial) + ' · 雅可比秩 ' + d.rank + '/6' + (d.version ? ' · 固件 ' + safe(d.version) : '') + '</p></div>' +
    '<table class="usbTable"><thead><tr><th>轴</th><th>角度</th><th>使能位</th></tr></thead><tbody>' + rows + '</tbody></table>');
}

function openPowerModal(note = '', isErr = false) {
  const blocks = ['left', 'right'].map(side => {
    const d = state.arms[side];
    const enCount = d ? d.bits.reduce((a, b) => a + b, 0) : 0;
    const enabled = d && enCount === 7;
    const summary = !d ? '未连接' : (enCount + '/7 ' + (enabled ? '已使能' : '未全部使能'));
    const detailLine = d ? '<p class="muted" style="margin:4px 0 8px">' + safe(d.detail) + '</p>' : '';
    return '<div class="modalBox"><div class="modalRow"><strong><span class="dot ' + side + '"></span> ' + SIDES[side] + '</strong><span class="' + (d && !enabled ? 'bad' : 'muted') + '">' + summary + '</span></div>' +
      detailLine +
      '<div class="modalRow">' +
      '<button class="primary" data-pwr="' + side + ':1"' + (!d ? ' disabled' : '') + '>上使能</button>' +
      '<button class="line" data-rst="' + side + '"' + (!d ? ' disabled' : '') + '>状态复位</button>' +
      '<button class="danger" data-pwr="' + side + ':0"' + (!d ? ' disabled' : '') + '>下使能</button>' +
      '<button class="line" data-zero="' + side + '"' + (!d ? ' disabled' : '') + '>回零</button>' +
      '</div></div>';
  }).join('');
  const noteHtml = note ? '<p class="' + (isErr ? 'bad' : 'muted') + '" style="margin:8px 0 4px">' + safe(note) + '</p>' : '';
  showModal('电源 / 使能与高危操作',
    '<p class="muted">若处于待机/急停无法上使能，可先点「状态复位」再点「上使能」。真机下使能前请确保有机械承托。</p>' + noteHtml + blocks);
  $$('[data-pwr]').forEach(b => b.onclick = async () => {
    const [side, en] = b.dataset.pwr.split(':');
    const enable = en === '1';
    if (!enable && state.live && !b.dataset.confirmed) {
      b.dataset.confirmed = '1';
      b.textContent = '确认下使能';
      return;
    }
    const r = await request({ kind: 'power', side, enable });
    openPowerModal(r.error || r.message || '', !!r.error);
  });
  $$('[data-rst]').forEach(b => b.onclick = async () => {
    const r = await request({ kind: 'reset', side: b.dataset.rst });
    openPowerModal(r.error || r.message || '', !!r.error);
  });
  $$('[data-zero]').forEach(b => b.onclick = async () => {
    const side = b.dataset.zero;
    if (state.live && !b.dataset.confirmed) {
      b.dataset.confirmed = '1';
      b.textContent = '确认回零';
      return;
    }
    await request({ kind: 'command', side, line: 'nero_ctrl_go_zero.py --arm ' + side + ' --percent ' + state.speed, direct: true });
    $('#modal').close();
  });
}
$('#powerBtn').onclick = openPowerModal;

function openUsbModal(adapters, cfg) {
  const opts = sel => '<option value="">（未绑定）</option>' +
    adapters.map(a => '<option value="' + safe(a.serial) + '"' + (a.serial === sel ? ' selected' : '') + '>' + safe(a.serial) + ' (' + safe(a.location) + ')</option>').join('') +
    (sel && !adapters.some(a => a.serial === sel) ? '<option value="' + safe(sel) + '" selected>' + safe(sel) + ' (未插入)</option>' : '');
  const rows = ['left', 'right'].map(side => {
    const isConn = state.connected.includes(side);
    const sn = (cfg[side] && cfg[side].serial) || '';
    return '<tr><th>' + SIDES[side] + '</th><td><select data-bind-side="' + side + '">' + opts(sn) + '</select></td><td>' +
      (isConn ? '<button class="line" data-disc="' + side + '">断开</button>' : '<button class="primary" data-conn="' + side + '">连接</button>') +
      '</td></tr>';
  }).join('');
  showModal('连接 gs_usb 设备',
    (adapters.length ? '<p class="muted">发现 ' + adapters.length + ' 个 gs_usb 适配器，支持单臂/双臂任意 USB 口独立连接。</p>' : '<p class="bad">当前未检测到 gs_usb 适配器。</p>') +
    '<table class="usbTable"><thead><tr><th>机械臂</th><th>适配器序列号</th><th>操作</th></tr></thead><tbody>' + rows + '</tbody></table>' +
    '<div class="modalRow" style="justify-content:flex-end"><button class="line" id="rescanUsb">重新扫描</button><button class="primary" id="connAllUsb">全部连接</button><button class="line" id="discAllUsb">全部断开</button></div>');
  $$('[data-bind-side]').forEach(sel => sel.onchange = () => request({ kind: 'bind_usb', side: sel.dataset.bindSide, serial: sel.value }));
  $$('[data-conn]').forEach(btn => btn.onclick = async () => {
    const side = btn.dataset.conn, serial = $('[data-bind-side="' + side + '"]').value;
    if (serial) await request({ kind: 'bind_usb', side, serial });
    const r = await request({ kind: 'connect', side, serial });
    if (!r.error) $('#modal').close();
  });
  $$('[data-disc]').forEach(btn => btn.onclick = async () => {
    await request({ kind: 'disconnect', side: btn.dataset.disc });
    const s = await request({ kind: 'scan_usb' });
    openUsbModal(s.adapters || [], s.config || state.config);
  });
  $('#rescanUsb').onclick = async () => { const s = await request({ kind: 'scan_usb' }); openUsbModal(s.adapters || [], s.config || state.config); };
  $('#connAllUsb').onclick = async () => { const r = await request({ kind: 'connect', side: 'all' }); if (!r.error) $('#modal').close(); };
  $('#discAllUsb').onclick = async () => { await request({ kind: 'disconnect', side: 'all' }); const s = await request({ kind: 'scan_usb' }); openUsbModal(s.adapters || [], s.config || state.config); };
}
function refreshOrin(r) {
  const b = state.base, cam = state.camera;
  const note = $('#orinNote');
  if (r.error || r.message) {
    note.className = r.error ? 'bad' : 'muted';
    note.textContent = r.error || r.message;
  }
  for (const side of ['left', 'right']) {
    const link = state.ports[side], online = state.connected.includes(side);
    const btn = $('#orin-' + side);
    btn.textContent = online ? '断开' : '连接';
    btn.disabled = state.lost || (!online && !link?.up);
    $('#port-' + side).textContent = link ? link.iface + ' · ' + link.serial.slice(-8) + (link.up ? '' : ' · 未启动') : '适配器未找到';
  }
  $('#baseRead').textContent = state.lost ? '已断开' : b.error || (b.iface + ' · 电池 ' + fmt(b.voltage) + ' V · 纵向 ' +
    fmt(b.vx,3) + ' m/s · 横向 ' + fmt(b.vy,3) + ' m/s · 角速度 ' + fmt(b.omega,3) + ' rad/s · 故障码 0x' +
    Number(b.fault).toString(16).padStart(4, '0'));
  $('#baseRead').className = b.error || b.fault ? 'bad' : 'muted';
  $('#toggleCamera').textContent = cam.active ? '停止预览' : '开始预览';
  $$('#orinPanel .modalRow button').forEach(btn => btn.disabled = state.lost);
  const rows = cam.frames || [];
  $('#camRead').textContent = cam.error || (cam.active ? (rows.length ? rows.length + ' 台在线 · 关闭窗口后可在两侧面板切换彩色和深度' : '等待画面…') : '预览已关闭');
  const grid = $('#camGrid');
  const key = rows.map(f => f.serial).join(',');
  if (key !== grid.dataset.key) {
    grid.dataset.key = key;
    grid.innerHTML = rows.map(f => '<div><p class="muted"></p><div class="dc1pair"><img alt="彩色"><img alt="深度"></div></div>').join('');
  }
  rows.forEach((f,i) => {
    const cell = grid.children[i];
    cell.querySelector('p').textContent = SIDES[f.side] + ' · ' + f.serial + ' · 有效深度 ' + fmt(f.valid / 2560) + '%';
    const images = cell.querySelectorAll('img');
    if (cell.dataset.frame !== String(f.depth_time)) {
      cell.dataset.frame = f.depth_time;
      images[0].src = 'data:image/jpeg;base64,' + f.color;
      images[1].src = 'data:image/jpeg;base64,' + f.depth;
    }
  });
}

function openOrin(r) {
  const arms = ['left','right'].map(s => '<tr><td>' + SIDES[s] + '</td><td class="mono" id="port-' + s +
    '"></td><td><button class="line" id="orin-' + s + '"></button></td></tr>').join('');
  showModal('Orin 设备 · j-agx.local', '<div id="orinPanel"><p id="orinNote"></p>' +
    '<table class="usbTable"><tbody>' + arms + '</tbody></table>' +
    '<div class="modalRow"><button class="line" id="orinRefresh">刷新设备</button><button class="line" id="orinOff">断开双臂</button><button class="primary" id="orinBoth">连接双臂</button></div>' +
    '<div class="modalBox"><strong>底盘 · 静默监听</strong><p id="baseRead"></p></div>' +
    '<div class="modalRow"><strong>大白 DC1</strong><button class="line" id="toggleCamera"></button></div>' +
    '<p class="muted" id="camRead"></p><div id="camGrid"></div></div>');
  for (const side of ['left','right']) {
    $('#orin-' + side).onclick = () => request({kind:state.connected.includes(side) ? 'disconnect' : 'connect', side});
  }
  $('#orinBoth').onclick = () => request({kind:'connect',side:'all'});
  $('#orinOff').onclick = () => request({kind:'disconnect',side:'all'});
  $('#orinRefresh').onclick = () => request({kind:'scan_usb'});
  $('#toggleCamera').onclick = () => request({kind:'camera', enabled:!state.camera.active});
  refreshOrin(r);
}

$('#modal').addEventListener('close', () => {
  if (!$('#modal').open && ($('#orinPanel') || $('#wristZoom'))) $('#inside').replaceChildren();
});

$('#usb').onclick = async () => {
  if (!state.live) return;
  const s = await request({ kind: 'scan_usb' });
  if (state.remote) {
    if (!s.error) openOrin(s);
    return;
  }
  openUsbModal(s.adapters || [], s.config || state.config);
};

function openSettingsModal() {
  const logsHtml = historyLog.slice(0, 20).map(x =>
    '<div class="logItem' + (x.isErr ? ' err' : '') + '"><time>' + x.t + '</time><b>' + safe(x.tag) + '</b><span>' + safe(x.text) + '</span></div>'
  ).join('') || '<p class="muted">暂无操作记录</p>';
  showModal('视图设置 / 高级命令 / 日志',
    '<div class="modalBox"><div class="modalRow"><div><strong>左肩显示修正 (−90°)</strong><p class="muted">仅旋转三维预览中的左臂安装座，不影响真实关节角或运动指令。</p></div>' +
    '<button id="toggleMount" class="' + (state.mountCorrected ? 'primary' : 'line') + '">' + (state.mountCorrected ? '已开启' : '已关闭') + '</button></div></div>' +
    '<div class="modalBox"><strong>单行终端命令</strong><p class="muted" style="margin:4px 0 6px">直接执行项目 CLI 指令（如查询固件或精确指定 7 轴角度）</p>' +
    '<textarea id="cliBox" class="cmdInput">python3 实机/nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 5 --percent 15</textarea>' +
    '<div class="modalRow" style="justify-content:flex-end;margin-bottom:0"><button class="primary" id="runCli">执行指令</button></div></div>' +
    '<div class="modalBox"><strong>最近操作记录</strong><div class="logList">' + logsHtml + '</div></div>');
  $('#toggleMount').onclick = async () => {
    await request({ kind: 'mount', enabled: !state.mountCorrected });
    openSettingsModal();
  };
  $('#runCli').onclick = async () => {
    const line = $('#cliBox').value.trim();
    const side = state.target === 'right' ? 'right' : 'left';
    await request({ kind: 'command', side, line, direct: true });
    $('#modal').close();
  };
}
$('#settingsBtn').onclick = openSettingsModal;

function openSavePreset() {
  showModal('保存当前位姿为预设',
    '<p class="muted">将当前左右臂关节角保存为命名快捷键，可在任一面板调用。</p>' +
    '<div class="modalRow" style="margin-top:14px"><input id="presetName" type="text" placeholder="例如：抓取预备位" style="flex:1;height:38px;border:1px solid #cfd8ea;border-radius:8px;padding:0 10px"><button class="primary" id="doSavePreset">保存</button></div>');
  $('#presetName').focus();
  $('#doSavePreset').onclick = async () => {
    const name = $('#presetName').value.trim();
    if (!name) return;
    await request({ kind: 'preset', action: 'save', name });
    $('#modal').close();
  };
}

$('#helpBtn').onclick = () => showModal('双臂操作说明',
  '<div class="modalBox"><strong>独立与联动</strong><p>独立时左右各控本臂。同向或镜像时，位置、姿态、关节和预设位联动，夹爪始终分侧。镜像以操作的面板为准，另一侧反转 X 位移、Pitch 和 Yaw，关节按镜像符号调整。</p></div>' +
  '<div class="modalBox"><strong>点动与长按</strong><p>点击关节 ± 使用单击角度。按住约 0.3 秒后，每步微调 0.5°。夹爪收拢或张开每步 1 mm，全闭合 0 mm，全张开 70 mm。开合会使能夹爪。松开、移出或切走窗口停止追加，最后一小步可能仍在执行。</p></div>' +
  '<div class="modalBox"><strong>机身坐标系</strong><p>机器人自身 +X 向右、+Y 向前、+Z 向上。Roll、Pitch、Yaw 分别绕经过法兰中心且平行于机身 X、Y、Z 的轴旋转。下使能位只回位，不自动失能。</p></div>' +
  '<div class="modalBox"><strong>快捷键</strong><p>1 / 2 选择键盘控制左臂或右臂，3 / 4 选择同向或镜像。W / S 前后，A / D 左右，E / Q 上下。⌘Z 撤销关节运动。空格发送运动保持请求，不能代替硬件急停。</p></div>');

window.addEventListener('keydown', e => {
  if (e.key === 'Escape') cancelPress();
  if (e.key === ' ' && (!$('#modal').open || press)) {
    e.preventDefault();
    if (!e.repeat) $('#stopBtn').click();
    return;
  }
  if ($('#modal').open || ['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName)) return;
  const k = e.key.toLowerCase();
  const map = { '1':'left', '2':'right', '3':'both', '4':'mirror' };
  if (press) { if (map[k]) cancelPress(); else return; }
  if ((e.metaKey || e.ctrlKey) && k === 'z') { e.preventDefault(); $('#undoBtn').click(); return; }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (map[k]) { selectTarget(map[k]); return; }
  const action = {w:'1 1',s:'1 -1',a:'0 -1',d:'0 1',e:'2 1',q:'2 -1'}[k];
  if (action) {
    e.preventDefault();
    PANELS[state.target === 'right' ? 'right' : 'left'].querySelector('[data-act="xyz ' + action + '"]').click();
  }
});

/* Automated self-test used by studio.py --ui-test */
async function exercise() {
  const delay = ms => new Promise(res => setTimeout(res, ms));
  const assert = (ok, name) => { if (!ok) throw Error(name); };
  const click = async s => {
    const el = $(s);
    assert(el && !el.disabled, s);
    el.click();
    for (let i = 0; waiting && i < 200; i++) await delay(40);
    await delay(25);
    assert(!waiting, 'timeout ' + s);
  };
  try {
    assert($('#model').naturalWidth > 0 && $('#modelTop').naturalWidth > 0 && $('#modelFront').naturalWidth > 0, 'multi-view render');
    assert($('[data-mode="orin"]') && $('[data-mode="live"]'), 'remote/local routes');
    // Exercise the remote dialog with fixtures only. Do not open an SSH session.
    const saved = {...state};
    const fixture = {live:true, remote:true, arms:{}, connected:[], ports:{
      left:{iface:'can0', serial:'DEMO0001', up:true}, right:{iface:'can1', serial:'DEMO0002', up:false}
    }, base:{iface:'can2', voltage:26, fault:0, vx:0, vy:0, omega:0}, camera:{active:false}};
    window.receive({...fixture,push:true});
    const wristRows = [
      {side:'right', serial:'TEST-R', color:'Yw==', depth:'ZA==', depth_time:14, color_time:10},
      {side:'left', serial:'TEST-L', color:'YQ==', depth:'Yg==', depth_time:12, color_time:8}
    ];
    const camera = {bindings:{left:'TEST-L',right:'TEST-R'}, active:true, frames:wristRows};
    window.receive({...fixture,push:true,camera});
    const lw = wrists.left, rw = wrists.right;
    const shows = (w,b64) => !w.img.hidden && w.img.getAttribute('src') === 'data:image/jpeg;base64,'+b64;
    assert(shows(lw,'YQ==') && shows(rw,'Yw=='), 'camera routing by serial');
    lw.root.querySelector('[data-feed="depth"]').click();
    assert(shows(lw,'Yg==') && shows(rw,'Yw=='), 'independent camera selection');
    for (const button of $$('.arm button, .shared button, #stopBtn')) {
      const rect = button.getBoundingClientRect();
      assert(rect.height >= 20 && rect.top >= 0 && rect.bottom <= innerHeight+1 && rect.left >= 0 && rect.right <= innerWidth+1,
        'wrist layout ' + button.textContent + ' ' + rect.height);
    }
    window.receive({...fixture,push:true,camera:{...camera,frames:[wristRows[0]]}});
    assert(lw.img.hidden && !lw.img.hasAttribute('src') && shows(rw,'Yw=='), 'missing left camera');
    lw.root.querySelector('[data-feed="color"]').click();
    openOrin({message:'离线窗口检查'});
    assert($('#baseRead').textContent.includes('26.0 V') && $('#orin-right').disabled && !$('#orin-left').disabled, 'Orin telemetry');
    window.receive({...fixture,push:true,lost:true,base:{},error:'离线断线测试'});
    assert(!$('#baseRead').textContent.includes('26.0 V') && $('#orinBoth').disabled, 'stale Orin state');
    $('#modal').close();
    Object.assign(state,saved);
    renderAll();

    const waitReply = async () => {
      for (let i = 0; waiting && i < 150; i++) await delay(40);
      assert(!waiting, 'request timeout');
    };
    const left = '[data-side="left"] ', right = '[data-side="right"] ';
    const j1 = '.jointRow[data-joint="1"] [data-jjog="1"]';
    const down = (node, type, id = 7) => {
      const b = node.getBoundingClientRect();
      node.dispatchEvent(new PointerEvent(type, { bubbles:true, pointerId:id, isPrimary:true, button:0, pointerType:'mouse',
        clientX:b.x+b.width/2, clientY:b.y+b.height/2, buttons:['pointerdown','pointermove'].includes(type) ? 1 : 0 }));
    };
    assert($$('.jointRow').length === 14 && $$('[data-preset]').length === 6, 'full panels');
    for (const b of $$('.arm button, .shared button, #stopBtn')) {
      if (b.closest('.wrist[hidden]')) continue;
      const r = b.getBoundingClientRect();
      assert(r.height >= 20 && r.top >= 0 && r.bottom <= innerHeight + 1 && r.left >= 0 && r.right <= innerWidth + 1,
        'button clipped: ' + b.textContent);
    }
    const z0 = state.arms.left.pose[2];
    await click(left + '[data-act="xyz 2 1"]');
    assert(Math.abs(state.arms.left.pose[2] - z0 - 10) < 0.2, 'nudge +Z');
    await click('#undoBtn');
    const start = state.arms;
    await click('[data-target="mirror"]');
    await click(right + '[data-act="xyz 0 1"]');
    assert(state.arms.right.pose[0] > start.right.pose[0]+9 && state.arms.left.pose[0] < start.left.pose[0]-9, 'right mirror');
    await click('#undoBtn');
    await click('[data-target="single"]');
    await click(right + j1);
    assert(state.arms.right.q[0] === start.right.q[0] + state.degStep && state.arms.left.q[0] === start.left.q[0], 'single arm');
    await click('#undoBtn');
    const button = $(left + j1);
    down(button,'pointerdown');
    assert(press && press.el === button, 'joint pointerdown');
    window.receive({push:true,live:false,arms:state.arms,view:'iso'});
    assert(button === $(left + j1), 'telemetry replaced jog');
    for (let i=0; i<80 && press && state.arms.left.q[0]<start.left.q[0]+1; i++) await delay(40);
    down(button,'pointerup');
    await waitReply();
    const held = state.arms.left.q[0];
    assert(held >= start.left.q[0]+1 && held < start.left.q[0]+state.degStep, 'joint repeat');
    await delay(260);
    assert(held === state.arms.left.q[0], 'joint continued after release');
    await click('#undoBtn');
    assert(state.arms.left.q[0] === start.left.q[0], 'undo one hold');
    down(button, 'pointerdown');
    down(button, 'pointerup');
    await waitReply();
    assert(Math.abs(state.arms.left.q[0]-start.left.q[0]-state.degStep)<.001, 'short pointer tap');
    await click('#undoBtn');
    await click(left + '[data-grip="open"]');
    await click(right + '[data-grip="close"]');
    assert(state.arms.left.gripper.value === .07 && !state.arms.right.gripper.value, 'gripper ends');
    const grip = $(right + '[data-grip-jog="1"]');
    down(grip, 'pointerdown');
    for (let i=0; i<80 && press && state.arms.right.gripper.value<.002; i++) await delay(40);
    down(grip, 'pointercancel');
    await waitReply();
    const measured = state.arms.right.gripper.value;
    await delay(270);
    assert(measured >= .002 && state.arms.right.gripper.value === measured && state.arms.left.gripper.value === .07, 'jaw cancel');
    down(button, 'pointerdown');
    window.dispatchEvent(new Event('blur'));
    down(button, 'pointerup');
    await delay(350);
    assert(!waiting && state.arms.left.q[0] === start.left.q[0], 'lost focus');
    down(button,'pointerdown');
    down($(right+j1),'pointermove');
    assert(!press, 'leaving the button');
    down(button,'pointerdown');
    await click('#stopBtn');
    assert(!press && state.arms.left.q[0] === start.left.q[0], 'stop cancels hold');
    await click(right + '[data-preset="初始位"]');
    assert(state.arms.right.q[0] === 0 && state.arms.left.q[0] === start.left.q[0], 'single preset');
    await click(right + '[data-preset="准备位"]');
    await click('#stopBtn');
    post({ kind: 'finished', result: 'UI PASS' });
  } catch (e) {
    post({ kind: 'finished', result: String(e) + ' ' + e.stack });
  }
}

request({ kind: 'start' }).then(() => {
  if (window.selfTesting) setTimeout(() => post({ kind: 'capture' }), 1000);
});
