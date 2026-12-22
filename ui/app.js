"use strict";
const $ = s => document.querySelector(s), $$ = s => Array.from(document.querySelectorAll(s));
const icons = {
  box: 'M4 7 12 3l8 4v10l-8 4-8-4ZM4 7l8 4 8-4m-8 4v10',
  cube: 'M3 7 12 2l9 5v10l-9 5-9-5ZM3 7l9 5 9-5m-9 5v10M7 5l9 5',
  chip: 'M5 5h14v14H5ZM9 9h6v6H9ZM8 2v3m8-3v3M8 19v3m8-3v3M2 8h3m-3 8h3m14-8h3m-3 8h3',
  refresh: 'M20 10a8 8 0 0 0-14-4L3 9m0-6v6h6m-5 5a8 8 0 0 0 14 4l3-3m0 6v-6h-6',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM9 9a3 3 0 1 1 5 2c-1 1-2 1-2 3m0 3v.1',
  power: 'M12 2v10M6 5a9 9 0 1 0 12 0',
  sliders: 'M3 7h4m4 0h10M3 17h10m4 0h4M7 7a2 2 0 1 1 4 0 2 2 0 1 1-4 0m6 10a2 2 0 1 1 4 0 2 2 0 1 1-4 0',
  cross: 'M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM12 2v5m0 10v5M2 12h5m10 0h5m-5-5h.1',
  code: 'M7 6 1 12l6 6M17 6l6 6-6 6M14 3l-4 18',
  gauge: 'M3 18a10 10 0 1 1 18 0H3Zm9-4 5-6',
  send: 'M21 3 3 10l8 3 3 8 7-18Zm0 0L11 13',
  activity: 'M2 12h5l3-8 4 16 3-8h5',
  expand: 'm9 6 6 6-6 6',
  close: 'M5 5l14 14M5 19 19 5',
};
function icon(n) {
  return '<svg class="ico" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="' + icons[n] + '"/></svg>';
}
$$('[data-ico]').forEach(i => i.innerHTML = icon(i.dataset.ico));

const sides = { left: "左臂", right: "右臂" };
const actions = { initial: "回初始位", zero: "回零", enable: "上使能", disable: "下使能", joints: "关节运动", position: "法兰运动" };
const state = {
  arms: {}, live: false, connected: [], config: {}, mountCorrected: false,
  side: 'left', tab: 'joint', step: 1, relative: true,
  rate: { left: 10, right: 10 }, limits: [], view: 'iso', direct: false,
};
const historyRows = [];
let lastRequest = "", waiting = false, resolveRequest = null, review = false, staged = null;

const current = () => state.arms[state.side];
const number = (v, d = 3) => String(Number(v.toFixed(d)));
const numInput = el => {
  if (!el.value.trim() || !Number.isFinite(el.valueAsNumber)) throw Error("请输入有效数字");
  return el.valueAsNumber;
};
const safe = value => String(value).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function mark(attr, active) {
  $$('[data-' + attr + ']').forEach(b => b.classList.toggle('on', b.dataset[attr] === active));
}

function log(message, error = false, cmd = "") {
  const time = new Date().toTimeString().slice(0, 8);
  const tag = error ? '错误' : lastRequest === 'mount' ? '预览' : state.live ? '真机' : '离线';
  const line = '<div class="entry ' + (error ? 'error' : '') + '"><time>' + time + '</time><b>' + tag + '</b><span>' + safe(message) + (cmd ? '<code>' + safe(cmd) + '</code>' : '') + '</span></div>';
  historyRows.unshift(line);
  historyRows.splice(100);
  $('#log').innerHTML = historyRows.slice(0, 8).join('');
  $('#log').scrollTop = 0;
}

function modal(title, html, confirm = false) {
  $('#modalTitle').textContent = title;
  $('#inside').innerHTML = html;
  $('#confirm').hidden = !confirm;
  review = confirm;
  $('#modal').showModal();
  $('#close').focus();
}

function closeModal() {
  if (waiting) return;
  $('#modal').close();
  if (review) { review = false; request({ kind: 'cancel' }); }
}
$('#back').onclick = $('#close').onclick = closeModal;
$('#modal').oncancel = e => { e.preventDefault(); closeModal(); };

function post(o) { window.webkit.messageHandlers.nero.postMessage(o); }

function request(req) {
  if (waiting) return Promise.reject(Error("上一条指令尚未完成"));
  lastRequest = req.kind;
  waiting = true;
  document.body.classList.add('busy');
  return new Promise(resolve => { resolveRequest = resolve; post(req); });
}

function renderMount(enabled) {
  state.mountCorrected = enabled === true;
  $('#mount').setAttribute('aria-pressed', String(state.mountCorrected));
  $('#mountDetail').textContent = state.mountCorrected ? '仅预览 · −90°' : '仅预览 · 关闭';
}

function updateImage(r) {
  if ('image' in r) {
    $('#model').hidden = !r.image;
    $('#empty').hidden = !!r.image;
    if (r.image) $('#model').src = 'data:image/png;base64,' + r.image;
  }
  if (r.renderError) {
    $('#empty').textContent = '模型未加载 · 仍可控制';
    log(r.renderError, true);
  } else {
    $('#empty').textContent = state.live ? '请点击「连接设备」接入机械臂' : '等待双臂数据';
  }
}

function updateStatusBar() {
  if (!state.live) {
    $('#status').textContent = '离线演练 · 不访问 USB/CAN';
    return;
  }
  if (state.connected.length) {
    const parts = state.connected.map(s => {
      const a = state.arms[s];
      return sides[s] + (a && a.rx_hz ? ' ' + a.rx_hz + 'Hz' : '');
    });
    $('#status').textContent = '实时长连接 · ' + parts.join(' / ');
  } else {
    $('#status').textContent = '真机模式 · 未连接（点击右上角「连接设备」）';
  }
}

window.receive = r => {
  state.arms = r.arms || {};
  state.live = !!r.live;
  state.connected = r.connected || [];
  state.view = r.view || 'iso';
  if (r.limits) state.limits = r.limits;
  if (r.config) state.config = r.config;
  renderMount(r.mount_corrected);
  updateImage(r);

  if (r.push) {
    renderCards();
    // Refresh live current-angle readouts without overwriting inputs being edited
    const d = current();
    if (d && state.tab === 'joint') {
      $$('.qvalue').forEach((el, i) => { el.textContent = number(d.q[i]) + '°'; });
    }
    updateStatusBar();
    return;
  }

  waiting = false;
  document.body.classList.remove('busy');
  if (r.message || r.error) log(r.error || r.message, !!r.error, r.command || (staged?.command ?? ""));
  if (lastRequest === 'view' || lastRequest === 'mount') mark('view', state.view);
  else if (lastRequest === 'cancel') staged = null;
  else if (!r.preview && !r.error) render();
  else if (r.error) { renderCards(); if (!current()) render(); }
  updateStatusBar();
  if (resolveRequest) {
    const fn = resolveRequest;
    resolveRequest = null;
    fn(r);
  }
};

function renderCards() {
  $('#pair').innerHTML = Object.entries(sides).map(([side, label]) => {
    const d = state.arms[side];
    const enabled = d ? d.bits.reduce((a, b) => a + b, 0) : 0;
    const tag = d ? (d.singular ? '奇异点' : d.state) : '未连接';
    const summary = d
      ? '<span>' + (state.live ? ('CAN ' + (d.rx_hz || 0) + 'Hz') : '模拟反馈') + '</span><span>' + enabled + '/7 使能</span><span>秩 ' + d.rank + '/6</span>'
      : '点击「连接设备」接入';
    return '<article class="card"><div class="bar"><button data-select="' + side + '"><span class="dot ' + side + '"></span>' + label + '</button><span class="label ' + (!d ? 'off' : d.code.slice(2, 4) !== '00' ? 'caution' : '') + '">' + tag + '</span></div><div class="summary">' + summary + '</div><div class="angles">' +
      Array.from({ length: 7 }, (_, i) => '<div><small>J' + (i + 1) + '</small><b>' + (d ? number(d.q[i]) + '°' : '—') + '</b></div>').join('') +
      '<button class="info" data-info="' + side + '">详情 ↗</button></div><div class="stamp"><span>' + (d ? d.serial : '未连接') + '</span><span>' + (d ? d.time : '—') + '</span></div></article>';
  }).join('');
  $$('[data-select]').forEach(b => b.onclick = () => selectSide(b.dataset.select));
  $$('[data-info]').forEach(b => b.onclick = () => showInfo(b.dataset.info));
}

function showInfo(side) {
  const d = state.arms[side];
  if (!d) { modal(sides[side] + ' · 未连接', '请点击右上角「连接设备」扫描并连接该机械臂。'); return; }
  const data = [
    d.detail,
    (state.live ? 'SN ' + d.serial + ' · ' + (d.rx_hz || 0) + ' Hz' : '离线模型') + '　' + d.time,
    '状态帧 ' + d.code,
    '使能位　' + d.bits.join('  '),
    '速度 rad/s　' + (d.velocity ? d.velocity.map(v => number(v)).join('  ') : '—'),
    '法兰 ' + (d.measured ? '反馈' : '正解') + ' XYZ (mm) / RPY (°)\n' + d.pose.map(v => number(v, 2)).join('   '),
    '模型雅可比秩 ' + d.rank + '/6',
  ];
  if (d.version) data.push('固件版本 ' + d.version);
  modal(sides[side] + ' · 实时状态', safe(data.join('\n\n')));
}

function setRate(v) { state.rate[state.side] = v; $('#rate').value = v; $('#slider').value = v; }
function getRate() {
  const n = numInput($('#rate'));
  if (!Number.isInteger(n) || n < 1 || n > 100) throw Error('速度请填写 1 到 100 的整数');
  return n;
}
$('#slider').oninput = e => setRate(+e.target.value);
$('#rate').onchange = () => { try { setRate(getRate()); } catch (e) { log(e.message, true); setRate(state.rate[state.side]); } };
$('#direct').onchange = e => { state.direct = e.target.checked; };
function selectSide(s) { state.side = s; render(); }

function render() {
  const d = current(), enabled = d && d.bits.every(Boolean);
  document.body.classList.toggle('live', state.live);
  document.body.classList.toggle('rightArm', state.side === 'right');
  $('#warning').hidden = !state.live;
  $('#usb').hidden = !state.live;
  mark('mode', state.live ? 'live' : 'sim');
  mark('side', state.side);
  mark('view', state.view);
  mark('tab', state.tab);
  $('#source').textContent = state.live ? '实时姿态' : '离线模型';
  $('#drive').innerHTML = icon('power') + (enabled ? '下使能' : '上使能');
  $('#drive').classList.toggle('enable', !enabled);
  $('#drive').disabled = !d;
  renderCards();
  setRate(state.rate[state.side]);
  const pos = state.tab === 'position', txt = state.tab === 'text';
  $('#send span').textContent = txt ? '执行指令' : (pos ? '发送位置目标' : '发送关节目标');
  $('#send').disabled = !txt && !d;
  $('#zero').disabled = !d;
  $('#initial').disabled = !d;
  if (txt) { textPanel(); return; }
  if (!d) {
    $('#content').innerHTML = '<div class="spot">尚未连接' + sides[state.side] + '。<br>点击右上角「连接设备」选择 gs_usb 适配器，支持单臂或双臂独立连接。</div>';
    return;
  }
  if (pos) positionPanel(d); else jointPanel(d);
}

function jointPanel(d) {
  $('#content').innerHTML =
    '<div class="step"><div>点动步长<div class="switch">' + [0.5, 1, 5, 10].map(v => '<button data-step="' + v + '">' + v + '°</button>').join('') + '</div></div><button class="flat" id="reset">同步当前角</button></div>' +
    '<div class="row caption"><span>轴</span><span>当前角度</span><span>关节范围</span><span>目标角度 (°)</span></div>' +
    d.q.map((q, i) => {
      const [a, b] = state.limits[i] || [-154, 154];
      const zero = -100 * a / (b - a), x = 100 * (q - a) / (b - a);
      return '<div class="row"><strong>J' + (i + 1) + '</strong><span class="qvalue">' + number(q) + '°</span><div class="scale" title="' + a + '° 至 ' + b + '°" style="--zero:' + zero + '%"><b style="left:' + Math.min(zero, x) + '%;width:' + Math.abs(x - zero) + '%"></b><i style="left:' + x + '%"></i></div><div class="adjust"><button aria-label="减少 J' + (i + 1) + '" data-minus="' + i + '">−</button><input class="goal" aria-label="J' + (i + 1) + ' 目标角" type="number" step=".1" min="' + a + '" max="' + b + '" value="' + q + '"><button aria-label="增加 J' + (i + 1) + '" data-plus="' + i + '">+</button></div></div>';
    }).join('');
  mark('step', String(state.step));
  $$('[data-step]').forEach(b => b.onclick = () => { state.step = +b.dataset.step; mark('step', b.dataset.step); });
  $('#reset').onclick = () => jointPanel(current() || d);
  $$('.goal').forEach((e, i) => {
    const update = () => e.parentNode.classList.toggle('changed', e.valueAsNumber !== (current() || d).q[i]);
    e.oninput = () => { e.dataset.absolute = 'yes'; update(); };
    function inc(sign) {
      try {
        const delta = Math.round(sign * state.step * 1000) / 1000;
        const v = Math.round((numInput(e) + delta) * 1000) / 1000;
        if (v < +e.min || v > +e.max) throw Error('目标超出 J' + (i + 1) + ' 的关节范围');
        e.value = v;
        update();
        if (state.direct) {
          submit(motion('move_j', '--joint ' + (i + 1) + ' --delta-deg ' + delta), true);
        }
      } catch (x) { log(x.message, true); }
    }
    e.previousElementSibling.onclick = () => inc(-1);
    e.nextElementSibling.onclick = () => inc(1);
  });
}

function positionPanel(d) {
  const fields = (list, start) => '<div class="fields">' + list.map((n, i) => '<label>' + n + '<input type="number" step="1" class="xyz" value="' + (state.relative ? 0 : d.pose[start + i]) + '"></label>').join('') + '</div>';
  $('#content').innerHTML =
    '<div class="step"><div class="switch"><button id="rel" class="' + (state.relative ? 'on' : '') + '">相对位移</button><button id="abs" class="' + (!state.relative ? 'on' : '') + '">绝对位置</button></div><span class="muted">单臂基座系</span></div>' +
    '<div class="spot">当前法兰 · ' + (d.measured ? '反馈' : '正解') + '<div class="mono">XYZ　' + d.pose.slice(0, 3).join('　') + ' mm<br>RPY　' + d.pose.slice(3).join('　') + ' °</div></div>' +
    fields(['X (mm)', 'Y (mm)', 'Z (mm)'], 0) + (state.relative ? '' : fields(['Roll (°)', 'Pitch (°)', 'Yaw (°)'], 3)) +
    '<p class="muted">' + (state.relative ? '保持当前姿态。' : '使用指定姿态。') + '通过本地局部逆解求解后下发 MOVE_J。</p>';
  $('#rel').onclick = () => { state.relative = true; positionPanel(current() || d); };
  $('#abs').onclick = () => { state.relative = false; positionPanel(current() || d); };
}

function command(name, params = '') { return 'python3 实机/nero_' + name + '.py --arm ' + state.side + (params ? ' ' + params : ''); }
function motion(name, params = '') { return command('ctrl_' + name, (params ? params + ' ' : '') + '--percent ' + getRate()); }

function textPanel() {
  const rows = [
    ['查询当前臂固件版本', command('read_firmware')],
    ['J1 增加 5°', motion('move_j', '--joint 1 --delta-deg 5')],
    ['法兰沿 X 增加 10 mm', motion('move_p', '--delta-mm 10 0 0')],
  ];
  $('#content').innerHTML =
    '<div class="step"><b>输入单条命令</b><span class="muted">直接解析并下发</span></div>' +
    '<textarea id="cmd" spellcheck="false" aria-label="命令"></textarea>' +
    rows.map(([n], i) => '<button class="snippet" data-snippet="' + i + '">' + icon('code') + n + '</button>').join('');
  $('#cmd').value = rows[0][1];
  $$('[data-snippet]').forEach(b => b.onclick = () => $('#cmd').value = rows[+b.dataset.snippet][1]);
}

async function submit(line, forceDirect = false) {
  if (waiting) return;
  const direct = forceDirect || state.direct;
  const r = await request({ kind: 'command', side: state.side, line, direct });
  if (r.error) { modal("指令失败", safe(r.error)); return; }
  if (!r.preview) return;
  const p = r.preview;
  staged = p;
  let info = '<pre>' + safe(p.command) + '</pre>';
  if (p.q) info += '<p>目标 J1–J7 (°)　' + p.q.join('　') + '</p><p>速度 ' + p.percent + '%</p>';
  if (state.live && p.action === 'disable') info += '<p class="bad">失能可能导致机械臂下落，请确保已做好机械承托。</p>';
  $('#commit').textContent = state.live ? '立即发送给' + sides[p.side] : '执行演练';
  modal((state.live ? '真机' : '离线') + ' · ' + sides[p.side] + ' · ' + actions[p.action], info, true);
}

$('#commit').onclick = async () => {
  if (!review || waiting) return;
  review = false;
  $('#modal').close();
  const r = await request({ kind: 'execute' });
  staged = null;
  if (r.error) modal("执行失败", safe(r.error));
};

$('#send').onclick = () => {
  try {
    if (state.tab === 'text') return submit($('#cmd').value.trim());
    if (state.tab === 'position') {
      const a = $$('.xyz').map(numInput);
      return submit(motion("move_p", state.relative ? '--delta-mm ' + a.join(' ') : '--xyz-mm ' + a.slice(0, 3).join(' ') + ' --rpy-deg ' + a.slice(3).join(' ')));
    }
    const qs = $$('.goal').map(numInput), old = current().q;
    const changed = qs.map((v, i) => v !== old[i] ? i : -1).filter(i => i >= 0);
    if (!changed.length) throw Error("请先调整关节或输入目标角度");
    const i = changed[0];
    return submit(motion('move_j', changed.length === 1
      ? '--joint ' + (i + 1) + ($$('.goal')[i].dataset.absolute ? ' --deg ' + qs[i] : ' --delta-deg ' + number(qs[i] - old[i]))
      : '--joints ' + qs.join(' ')));
  } catch (e) { log(e.message, true); }
};

$('#initial').onclick = () => submit(motion('go_initial'));
$('#zero').onclick = () => submit(motion('go_zero'));
$('#drive').onclick = () => {
  const isEnabled = current()?.bits.every(Boolean);
  // Always confirm disable in live mode even when direct mode is checked
  submit(command(isEnabled ? 'ctrl_disable' : 'ctrl_enable'), state.direct && !(state.live && isEnabled));
};

function renderUsbManager(adapters, cfg) {
  const options = selected => '<option value="">（未绑定）</option>' +
    adapters.map(a => '<option value="' + safe(a.serial) + '"' + (a.serial === selected ? ' selected' : '') + '>' + safe(a.serial) + ' (' + safe(a.location) + ')</option>').join('') +
    (selected && !adapters.some(a => a.serial === selected) ? '<option value="' + safe(selected) + '" selected>' + safe(selected) + ' (未插入)</option>' : '');
  const rows = ['left', 'right'].map(side => {
    const isConn = state.connected.includes(side);
    const sn = (cfg[side] && cfg[side].serial) || '';
    return '<tr><th>' + sides[side] + '</th><td><select data-bind-side="' + side + '">' + options(sn) + '</select></td><td>' +
      (isConn
        ? '<button class="line" data-disc="' + side + '">断开</button>'
        : '<button class="primary" data-conn="' + side + '">连接</button>') +
      '</td></tr>';
  }).join('');
  const listHtml = adapters.length
    ? '<p>检测到 ' + adapters.length + ' 个 gs_usb 适配器，支持单臂或双臂独立连接（不限制 USB 口位置）。</p>'
    : '<p class="bad">当前未检测到 gs_usb 适配器，请检查 USB 线连接。</p>';
  modal('连接 gs_usb 设备',
    listHtml +
    '<table class="usbTable"><thead><tr><th>手臂</th><th>适配器序列号</th><th>状态</th></tr></thead><tbody>' + rows + '</tbody></table>' +
    '<div class="buttons" style="justify-content:flex-end;margin-top:12px"><button class="line" id="rescan">重新扫描</button><button class="primary" id="connAll">全部连接</button><button class="line" id="discAll">全部断开</button></div>',
    false);

  $$('[data-bind-side]').forEach(sel => {
    sel.onchange = async () => {
      await request({ kind: 'bind_usb', side: sel.dataset.bindSide, serial: sel.value });
    };
  });
  $$('[data-conn]').forEach(btn => {
    btn.onclick = async () => {
      const side = btn.dataset.conn;
      const serial = $('[data-bind-side="' + side + '"]').value;
      if (serial) await request({ kind: 'bind_usb', side, serial });
      const r = await request({ kind: 'connect', side, serial });
      if (r.error) modal('连接失败', safe(r.error));
      else { $('#modal').close(); }
    };
  });
  $$('[data-disc]').forEach(btn => {
    btn.onclick = async () => {
      await request({ kind: 'disconnect', side: btn.dataset.disc });
      const scanRes = await request({ kind: 'scan_usb' });
      renderUsbManager(scanRes.adapters || [], scanRes.config || state.config);
    };
  });
  $('#rescan').onclick = async () => {
    const scanRes = await request({ kind: 'scan_usb' });
    renderUsbManager(scanRes.adapters || [], scanRes.config || state.config);
  };
  $('#connAll').onclick = async () => {
    const r = await request({ kind: 'connect', side: 'all' });
    if (r.error) modal('连接失败', safe(r.error));
    else $('#modal').close();
  };
  $('#discAll').onclick = async () => {
    await request({ kind: 'disconnect', side: 'all' });
    const scanRes = await request({ kind: 'scan_usb' });
    renderUsbManager(scanRes.adapters || [], scanRes.config || state.config);
  };
}

$('#usb').onclick = async () => {
  if (!state.live || waiting) return;
  const r = await request({ kind: 'scan_usb' });
  if (r.error) modal("扫描失败", safe(r.error));
  else renderUsbManager(r.adapters || [], r.config || state.config);
};

$('#read').onclick = () => submit("python3 实机/nero_read_status.py");
$('#clear').onclick = () => { historyRows.splice(0); $('#log').textContent = ''; };
$('#history').onclick = () => modal('操作记录', historyRows.join('') || '暂无记录');
$('#help').onclick = () => modal("使用说明",
  '<b>离线演练</b>\n无需硬件即可调试界面、关节/位置目标和三维姿态预览。\n\n' +
  '<b>真机操控（实时长连接）</b>\n切换至「真机操控」后点「连接设备」，自动扫描所有 gs_usb 适配器，按序列号绑定左臂/右臂即可连接（支持单臂独立连接，不限制 USB 口位置，不强绑底盘）。\n\n' +
  '<b>直接执行</b>\n勾选控制面板右上角的「直接执行」后，点按 +/− 步进按钮或「发送目标」将直接下发指令，跳过二次确认弹窗（真机下使能仍会弹窗提示承托安全）。');

$$('[data-side]').forEach(b => b.onclick = () => selectSide(b.dataset.side));
$$('[data-tab]').forEach(b => b.onclick = () => { state.tab = b.dataset.tab; render(); });
$('#mount').onclick = async () => {
  if (waiting || review) return;
  const r = await request({ kind: 'mount', enabled: !state.mountCorrected });
  if (r.error || r.renderError) modal('无法更新预览', safe(r.error || r.renderError));
};
$$('[data-view]').forEach(b => b.onclick = () => request({ kind: 'view', view: b.dataset.view }));
$$('[data-mode]').forEach(b => b.onclick = () => {
  const m = b.dataset.mode;
  if (state.live === (m === 'live')) return;
  state.tab = 'joint';
  request({ kind: 'mode', mode: m });
});

async function exercise() {
  const delay = ms => new Promise(res => setTimeout(res, ms));
  const assert = (ok, name) => { if (!ok) throw Error(name); };
  const click = async s => {
    const el = $(s);
    assert(el && !el.disabled, s);
    el.click();
    for (let i = 0; waiting && i < 200; i++) await delay(50);
    await delay(25);
    assert(!waiting, 'timeout ' + s);
  };
  try {
    assert($('#usb').hidden && !state.live, 'offline start');
    assert($$('.goal').length === 7 && $$('.angles b').length === 14, 'joints');
    assert($('#model').naturalWidth > 0, 'model');
    const a = state.arms.left.q[0], b = state.arms.right.q[0];
    const original = $('#model').src;
    await click('#mount');
    assert(state.mountCorrected && $('#model').src !== original, 'corrected model');
    await click('#mount');
    assert(!state.mountCorrected && $('#model').src === original, 'restore model');
    await click('[data-plus="0"]');
    await click('#send');
    assert(review && Math.abs(staged.q[0] - (a + 1)) < 1e-3, 'preview');
    await click('#commit');
    assert(Math.abs(current().q[0] - (a + 1)) < 1e-3 && state.arms.right.q[0] === b, 'single joint');
    post({ kind: 'finished', result: 'UI PASS' });
  } catch (e) {
    post({ kind: 'finished', result: String(e) + ' ' + e.stack });
  }
}

request({ kind: "start" }).then(() => {
  if (window.selfTesting) setTimeout(() => post({ kind: "capture" }), 1200);
});
