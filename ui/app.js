"use strict";
const $ = s => document.querySelector(s), $$ = s => Array.from(document.querySelectorAll(s));
const icons = {
  box: 'M4 7 12 3l8 4v10l-8 4-8-4ZM4 7l8 4 8-4m-8 4v10',
  cube: 'M3 7 12 2l9 5v10l-9 5-9-5ZM3 7l9 5 9-5m-9 5v10M7 5l9 5',
  chip: 'M5 5h14v14H5ZM9 9h6v6H9ZM8 2v3m8-3v3M8 19v3m8-3v3M2 8h3m-3 8h3m14-8h3m-3 8h3',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM9 9a3 3 0 1 1 5 2c-1 1-2 1-2 3m0 3v.1',
  power: 'M12 2v10M6 5a9 9 0 1 0 12 0',
  gripper: 'M12 3v5M4 8h16v5l-3 4v4M4 8v5l3 4v4',
  sliders: 'M3 7h4m4 0h10M3 17h10m4 0h4M7 7a2 2 0 1 1 4 0 2 2 0 1 1-4 0m6 10a2 2 0 1 1 4 0 2 2 0 1 1-4 0',
  close: 'M5 5l14 14M5 19 19 5',
};
const icon = n => '<svg class="ico" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="' + icons[n] + '"/></svg>';
$$('[data-ico]').forEach(el => el.innerHTML = icon(el.dataset.ico));

const SIDES = { left: "左臂", right: "右臂" };
const state = {
  arms: {},
  live: false,
  connected: [],
  config: {},
  presets: ["准备位", "下使能位", "初始位"],
  mountCorrected: false,
  view: "iso",
  target: "left",
  distMm: 10,
  degStep: 5,
  speed: 5,
  subTab: "rpy",
  joint: 1,
  undoCount: 0,
};
const historyLog = [];
let waiting = false, resolveReq = null;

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
}

function addLog(text, isErr = false) {
  const t = new Date().toTimeString().slice(0, 8);
  historyLog.unshift({ t, tag: isErr ? '错误' : (state.live ? '真机' : '离线'), text, isErr });
  historyLog.splice(100);
}

function request(req) {
  if (waiting) return Promise.resolve({ error: "上一条指令执行中" });
  waiting = true;
  if (req.kind !== 'view' && req.kind !== 'start') {
    setReceipt('busy', '执行中', '正在处理指令…');
  }
  return new Promise(resolve => { resolveReq = resolve; post(req); });
}

function showModal(title, html) {
  $('#modalTitle').textContent = title;
  $('#inside').innerHTML = html;
  $('#modal').showModal();
  $('#closeModal').focus();
}
$('#closeModal').onclick = () => $('#modal').close();

function updateHeader() {
  setPressed('#mode button', 'mode', state.live ? 'live' : 'sim');
  $('#usb').hidden = !state.live;
  $('#source').textContent = state.live ? '真机实时' : '离线模型';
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
    pill.textContent = '真机 · ' + info;
  } else {
    pill.className = 'pill warn';
    pill.textContent = '真机未连接';
  }
}

function renderReadout() {
  const activeSides = (state.target === 'left' || state.target === 'right') ? [state.target] : ['left', 'right'];
  const tbody = $('#readoutBody');
  if (!tbody.querySelector('tr[data-side-row]')) {
    tbody.innerHTML = ['left', 'right'].map(side =>
      '<tr data-side-row="' + side + '">' +
        '<td><span class="armCell" data-pick="' + side + '"><span class="dot ' + side + '"></span>' + SIDES[side] + '</span></td>' +
        '<td data-col="x">—</td><td data-col="y">—</td><td data-col="z">—</td>' +
        '<td data-col="rank">—</td><td data-col="en">—</td>' +
        '<td><span class="statusBadge off" data-col="status">未连接</span></td>' +
        '<td><button class="miniBtn" data-detail="' + side + '">关节 ↗</button></td>' +
      '</tr>'
    ).join('');
    $$('[data-pick]').forEach(el => el.onclick = () => selectTarget(el.dataset.pick));
    $$('[data-detail]').forEach(btn => btn.onclick = () => openArmDetail(btn.dataset.detail));
  }
  ['left', 'right'].forEach(side => {
    const tr = tbody.querySelector('tr[data-side-row="' + side + '"]');
    if (!tr) return;
    const d = state.arms[side];
    tr.classList.toggle('selected', activeSides.includes(side));
    const enCount = d ? d.bits.reduce((a, b) => a + b, 0) : 0;
    const warning = d && d.feedback_warning;
    const badgeCls = !d ? 'off' : (warning || d.code.slice(2, 4) !== '00' ? 'warn' : '');
    const badgeTxt = !d ? '未连接' : (d.singular ? '奇异点' : d.state);
    tr.querySelector('[data-col="x"]').textContent = d ? fmt(d.pose[0], 1) : '—';
    tr.querySelector('[data-col="y"]').textContent = d ? fmt(d.pose[1], 1) : '—';
    tr.querySelector('[data-col="z"]').textContent = d ? fmt(d.pose[2], 1) : '—';
    tr.querySelector('[data-col="rank"]').textContent = d ? d.rank + '/6' : '—';
    tr.querySelector('[data-col="en"]').textContent = d ? enCount + '/7' : '—';
    const badge = tr.querySelector('[data-col="status"]');
    badge.className = 'statusBadge ' + badgeCls;
    badge.title = d ? d.detail : '';
    badge.textContent = badgeTxt + (warning ? ' · 反馈越界' : '');
  });
}

function updateJointDeck() {
  const deck = $('#subDeck');
  const refSide = state.target === 'right' ? 'right' : 'left';
  const d = state.arms[refSide];
  if (!deck.querySelector('.jointDeck')) {
    deck.innerHTML =
      '<div class="jointDeck">' +
        '<div class="jointPills">' +
          Array.from({ length: 7 }, (_, i) => {
            const j = i + 1;
            return '<button data-joint="' + j + '" aria-pressed="false"><b>J' + j + '</b><small>—</small></button>';
          }).join('') +
        '</div>' +
        '<div class="jointJog">' +
          '<button data-jjog="-1"></button>' +
          '<button data-jjog="1"></button>' +
        '</div>' +
      '</div>';
    $$('[data-joint]').forEach(b => b.onclick = () => { state.joint = +b.dataset.joint; updateJointDeck(); });
    $$('[data-jjog]').forEach(b => b.onclick = () => {
      flashBtn(b);
      request({ kind: 'nudge_joint', target: state.target, joint: state.joint, sign: +b.dataset.jjog, step_deg: state.degStep, percent: state.speed });
    });
  }
  $$('[data-joint]').forEach((b, i) => {
    const j = i + 1;
    b.setAttribute('aria-pressed', String(state.joint === j));
    b.querySelector('small').textContent = d ? fmt(d.q[i], 1) + '°' : '—';
  });
  const dec = deck.querySelector('[data-jjog="-1"]');
  const inc = deck.querySelector('[data-jjog="1"]');
  dec.dataset.act = 'joint ' + state.joint + ' -1';
  dec.textContent = '− 减小 J' + state.joint + ' (' + state.degStep + '°)';
  inc.dataset.act = 'joint ' + state.joint + ' 1';
  inc.textContent = '+ 增加 J' + state.joint + ' (' + state.degStep + '°)';
}

function renderSubDeck() {
  setPressed('#subTabs button', 'sub', state.subTab);
  const deck = $('#subDeck');
  if (state.subTab === 'rpy') {
    const items = [
      ['Roll −', 0, -1], ['Pitch −', 1, -1], ['Yaw −', 2, -1],
      ['Roll +', 0, 1], ['Pitch +', 1, 1], ['Yaw +', 2, 1],
    ];
    deck.innerHTML = '<div class="rpyGrid">' + items.map(([lbl, ax, sg]) =>
      '<button data-rpy="' + ax + ':' + sg + '" data-act="rpy ' + ax + ' ' + sg + '"><b>' + lbl + '</b><small>' + (sg > 0 ? '+' : '−') + state.degStep + '°</small></button>'
    ).join('') + '</div>';
    $$('[data-rpy]').forEach(b => b.onclick = () => {
      const [ax, sg] = b.dataset.rpy.split(':').map(Number);
      flashBtn(b);
      request({ kind: 'nudge_rpy', target: state.target, axis: ax, sign: sg, step_deg: state.degStep, percent: state.speed });
    });
    return;
  }

  if (state.subTab === 'joint') {
    updateJointDeck();
    return;
  }

  // preset tab
  deck.innerHTML = '<div class="presetDeck">' +
    state.presets.map(name =>
      '<button data-go-preset="' + safe(name) + '" data-act="preset ' + safe(name) + '">' + safe(name) + '</button>'
    ).join('') +
    '<button class="saveBtn" id="savePresetBtn">+ 保存当前位姿</button>' +
    '</div>';
  $$('[data-go-preset]').forEach(b => b.onclick = () => {
    flashBtn(b);
    request({ kind: 'preset', action: 'go', name: b.dataset.goPreset, target: state.target, percent: state.speed });
  });
  $('#savePresetBtn').onclick = openSavePreset;
}

function updateButtons() {
  setPressed('#targets button', 'target', state.target);
  setPressed('#distSteps button', 'dist', state.distMm);
  setPressed('#degSteps button', 'deg', state.degStep);
  setPressed('#speedBtns button', 'speed', state.speed);
  setPressed('.views button', 'view', state.view);
  $$('.axis [data-axes]').forEach(g => g.toggleAttribute('hidden', g.dataset.axes !== state.view));
  $('#undoBtn').disabled = state.undoCount <= 0;
}

function renderAll() {
  updateHeader();
  renderReadout();
  renderSubDeck();
  updateButtons();
}

function flashBtn(el) {
  if (!el) return;
  el.classList.add('flash');
  setTimeout(() => el.classList.remove('flash'), 160);
}

window.receive = r => {
  state.arms = r.arms || {};
  state.live = !!r.live;
  state.connected = r.connected || [];
  state.view = r.view || 'iso';
  state.mountCorrected = !!r.mount_corrected;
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

  if (r.push) {
    updateHeader();
    renderReadout();
    if (state.subTab === 'joint') updateJointDeck();
    return;
  }

  waiting = false;
  if (r.error) {
    const isWarn = /限位|逆解|行程|未连接|撤销/.test(r.error);
    setReceipt(isWarn ? 'warn' : 'error', isWarn ? '已拦截' : '错误', r.error);
    addLog(r.error, true);
  } else if (r.message) {
    setReceipt('ok', '就绪', r.message);
    addLog(r.message, false);
  }
  renderAll();
  if (resolveReq) {
    const fn = resolveReq;
    resolveReq = null;
    fn(r);
  }
};

function selectTarget(t) {
  state.target = t;
  renderAll();
}

/* Primary Remote Bindings */
$$('#targets button').forEach(b => b.onclick = () => selectTarget(b.dataset.target));
$$('#distSteps button').forEach(b => b.onclick = () => { state.distMm = +b.dataset.dist; updateButtons(); });
$$('#degSteps button').forEach(b => b.onclick = () => { state.degStep = +b.dataset.deg; renderSubDeck(); updateButtons(); });
$$('#speedBtns button').forEach(b => b.onclick = () => { state.speed = +b.dataset.speed; updateButtons(); });
$$('#subTabs button').forEach(b => b.onclick = () => { state.subTab = b.dataset.sub; renderSubDeck(); });
$$('.views button').forEach(b => b.onclick = () => request({ kind: 'view', view: b.dataset.view }));
$$('#mode button').forEach(b => b.onclick = () => {
  const m = b.dataset.mode;
  if (state.live === (m === 'live')) return;
  request({ kind: 'mode', mode: m });
});

$$('.dpad [data-act]').forEach(b => b.onclick = () => {
  const parts = b.dataset.act.split(' ');
  flashBtn(b);
  if (parts[0] === 'xyz') {
    request({ kind: 'nudge_xyz', target: state.target, axis: +parts[1], sign: +parts[2], step_mm: state.distMm, percent: state.speed });
  } else if (parts[0] === 'preset') {
    request({ kind: 'preset', action: 'go', name: parts[1], target: state.target, percent: state.speed });
  } else if (parts[0] === 'undo') {
    request({ kind: 'undo', percent: state.speed });
  }
});

$('#stopBtn').onclick = () => { flashBtn($('#stopBtn')); request({ kind: 'stop' }); };
$('#undoBtn').onclick = () => { flashBtn($('#undoBtn')); request({ kind: 'undo', percent: state.speed }); };

/* Isolated Modals: Power, USB, Settings, Detail, Preset Save, Help */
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

$('#gripperBtn').onclick = () => {
  const blocks = Object.entries(SIDES).map(([side, name]) =>
    '<div class="modalBox" data-grip-side="' + side + '">' +
    '<div class="modalRow"><strong><span class="dot ' + side + '"></span>' + name + '夹爪</strong>' +
    '<span class="muted">' + (state.arms[side] ? (state.live ? '真机' : '离线演练') : '未连接') + '</span></div>' +
    '<div class="modalRow"><label>开度 (mm) <input type="number" step="any" value="70" required data-width></label>' +
    '<label>夹持力 (N) <input type="number" step="any" value="1" required data-force></label></div>' +
    '<div class="modalRow"><button data-grip="read">读取</button><button class="primary" data-grip="width">设定开度</button>' +
    '<button data-grip="close">闭合</button><button data-grip="disable">夹爪失能</button></div>' +
    '<p class="muted" role="status"></p></div>'
  ).join('');
  showModal('AGX 夹爪', blocks);
  $$('[data-grip]').forEach(button => {
    const box = button.closest('[data-grip-side]');
    const side = box.dataset.gripSide;
    button.disabled = !state.arms[side];
    button.onclick = async () => {
      const width = box.querySelector('[data-width]'), force = box.querySelector('[data-force]');
      let args = button.dataset.grip;
      if (args === 'width' || args === 'close') {
        if ((args === 'width' && !width.reportValidity()) || !force.reportValidity()) return;
        args = (args === 'width' ? '--width-mm ' + width.value : 'close') + ' --force-n ' + force.value;
      }
      const line = 'nero_gripper_ctrl.py --arm ' + side + ' ' + args;
      const result = await request({ kind: 'command', side, line, direct: true });
      const receipt = box.querySelector('[role="status"]');
      receipt.className = result.error ? 'bad' : 'muted';
      receipt.textContent = result.error || result.message;
    };
  });
};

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
$('#usb').onclick = async () => {
  if (!state.live) return;
  const s = await request({ kind: 'scan_usb' });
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
    '<p class="muted">将当前左右臂关节角保存为命名快捷键，方便人或 Agent 一键复现。</p>' +
    '<div class="modalRow" style="margin-top:14px"><input id="presetName" type="text" placeholder="例如：抓取预备位" style="flex:1;height:38px;border:1px solid #cfd8ea;border-radius:8px;padding:0 10px"><button class="primary" id="doSavePreset">保存</button></div>');
  $('#presetName').focus();
  $('#doSavePreset').onclick = async () => {
    const name = $('#presetName').value.trim();
    if (!name) return;
    await request({ kind: 'preset', action: 'save', name });
    $('#modal').close();
  };
}

$('#helpBtn').onclick = () => showModal('遥控器按键与操作说明',
  '<div class="modalBox"><strong>机身坐标系</strong><p>以机器人自身为准，+X 向右，+Y 向前，+Z 向上。绝对位置以模型底盘原点为准。Roll、Pitch、Yaw 分别绕经过法兰中心的机身 X、Y、Z 轴旋转。</p>' +
  '<p>双臂同向时两侧做相同的增量运动。镜像以左臂为准，右臂反转 X 平移和 Pitch、Yaw 旋转方向。</p></div>' +
  '<div class="modalBox"><strong>键盘快捷键（人类盲操）</strong><p class="mono" style="margin-top:6px">' +
  '1 / 2 / 3 / 4　切换 左臂 / 右臂 / 双臂同向 / 左右镜像<br>' +
  'W / S　前移 (+Y) / 后移 (−Y)<br>' +
  'A / D　左移 (−X) / 右移 (+X)<br>' +
  'E / Q　抬高 (+Z) / 降低 (−Z)<br>' +
  'Space　立即停止运动<br>' +
  'Cmd+Z / Ctrl+Z　撤销上一步动作</p></div>' +
  '<div class="modalBox"><strong>面向 Agent 的交互设计</strong><p class="muted" style="margin-top:4px">所有高频遥控按钮固定坐标、零弹窗、大热区且自带方向/轴标签；顶部色条实时反馈每次点击的结果（就绪 / 已拦截 / 错误）；左侧主视角 + 俯视 + 正视三图同屏提供无歧义空间参照。</p></div>');

/* Keyboard shortcuts for fast human teleoperation */
window.addEventListener('keydown', e => {
  if ($('#modal').open) return;
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName)) return;
  const k = e.key.toLowerCase();
  if (k === ' ') { e.preventDefault(); $('#stopBtn').click(); return; }
  if ((e.metaKey || e.ctrlKey) && k === 'z') { e.preventDefault(); if (!$('#undoBtn').disabled) $('#undoBtn').click(); return; }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const targetMap = { '1': 'left', '2': 'right', '3': 'both', '4': 'mirror' };
  if (targetMap[k]) { selectTarget(targetMap[k]); return; }
  const actMap = {
    w: 'xyz 1 1', s: 'xyz 1 -1',
    a: 'xyz 0 -1', d: 'xyz 0 1',
    e: 'xyz 2 1', q: 'xyz 2 -1',
  };
  if (actMap[k]) {
    e.preventDefault();
    const btn = $('.dpad [data-act="' + actMap[k] + '"]');
    if (btn) btn.click();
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
    const z0 = state.arms.left.pose[2];
    await click('[data-act="xyz 2 1"]');
    assert(Math.abs(state.arms.left.pose[2] - (z0 + 10)) < 0.8, 'nudge +Z 10mm');
    await click('#undoBtn');
    assert(Math.abs(state.arms.left.pose[2] - z0) < 0.2, 'undo step');
    await click('[data-target="mirror"]');
    const lx0 = state.arms.left.pose[0], rx0 = state.arms.right.pose[0];
    await click('[data-act="xyz 0 1"]');
    assert(state.arms.left.pose[0] > lx0 + 5 && state.arms.right.pose[0] < rx0 - 5, 'mirror X nudge');
    await click('[data-target="left"]');
    await click('[data-sub="joint"]');
    const jogBtn = $('[data-jjog="1"]');
    const rowEl = $('tr[data-side-row="left"]');
    window.receive({ push: true, live: state.live, arms: state.arms, connected: state.connected, view: state.view, mount_corrected: state.mountCorrected });
    assert($('[data-jjog="1"]') === jogBtn && $('tr[data-side-row="left"]') === rowEl, 'push preserves DOM nodes');
    const j1Before = state.arms.left.q[0];
    await click('[data-jjog="1"]');
    assert(Math.abs(state.arms.left.q[0] - (j1Before + state.degStep)) < 0.05, 'single joint jog');
    await click('#stopBtn');
    post({ kind: 'finished', result: 'UI PASS' });
  } catch (e) {
    post({ kind: 'finished', result: String(e) + ' ' + e.stack });
  }
}

request({ kind: 'start' }).then(() => {
  if (window.selfTesting) setTimeout(() => post({ kind: 'capture' }), 1000);
});
