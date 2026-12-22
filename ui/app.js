"use strict";
const $=s=>document.querySelector(s), $$=s=>Array.from(document.querySelectorAll(s));
const icons={
 box:'M4 7 12 3l8 4v10l-8 4-8-4ZM4 7l8 4 8-4m-8 4v10',
 cube:'M3 7 12 2l9 5v10l-9 5-9-5ZM3 7l9 5 9-5m-9 5v10M7 5l9 5',
 chip:'M5 5h14v14H5ZM9 9h6v6H9ZM8 2v3m8-3v3M8 19v3m8-3v3M2 8h3m-3 8h3m14-8h3m-3 8h3',
 refresh:'M20 10a8 8 0 0 0-14-4L3 9m0-6v6h6m-5 5a8 8 0 0 0 14 4l3-3m0 6v-6h-6',
 help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM9 9a3 3 0 1 1 5 2c-1 1-2 1-2 3m0 3v.1',
 power:'M12 2v10M6 5a9 9 0 1 0 12 0',
 sliders:'M3 7h4m4 0h10M3 17h10m4 0h4M7 7a2 2 0 1 1 4 0 2 2 0 1 1-4 0m6 10a2 2 0 1 1 4 0 2 2 0 1 1-4 0',
 cross:'M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM12 2v5m0 10v5M2 12h5m10 0h5m-5-5h.1',
 code:'M7 6 1 12l6 6M17 6l6 6-6 6M14 3l-4 18',gauge:'M3 18a10 10 0 1 1 18 0H3Zm9-4 5-6',
 send:'M21 3 3 10l8 3 3 8 7-18Zm0 0L11 13',activity:'M2 12h5l3-8 4 16 3-8h5',
 expand:'m9 6 6 6-6 6',close:'M5 5l14 14M5 19 19 5'
};
function icon(n){return '<svg class="ico" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[n]+'"/></svg>'}
$$('[data-ico]').forEach(i=>i.innerHTML=icon(i.dataset.ico));
const sides={left:"左臂",right:"右臂"}, actions={initial:"回初始位",zero:"回零",enable:"上使能",disable:"下使能",joints:"关节运动",position:"法兰运动"};
const state={arms:{},live:false,mountCorrected:false,side:'left',tab:'joint',step:1,relative:true,rate:{left:1,right:1},limits:[],view:'iso'};
const historyRows=[];
let lastRequest="",waiting=false, resolveRequest, review=false, staged=null;
const current=()=>state.arms[state.side];
const number=(v,d=3)=>String(Number(v.toFixed(d)));
const numInput=el=>{if(!el.value.trim()||!Number.isFinite(el.valueAsNumber))throw Error("请输入有效数字");return el.valueAsNumber};
const safe=value=>String(value).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
function mark(attr,active){$$('[data-'+attr+']').forEach(b=>b.classList.toggle('on',b.dataset[attr]===active))}
function log(message,error=false,cmd=""){
 const time=new Date().toTimeString().slice(0,8);
 const line='<div class="entry '+(error?'error':'')+'"><time>'+time+'</time><b>'+(error?'未完成':lastRequest==='mount'?'预览':state.live?'真机':'离线')+'</b><span>'+safe(message)+(cmd?'<code>'+safe(cmd)+'</code>':'')+'</span></div>';
 historyRows.unshift(line);historyRows.splice(100);
 $('#log').innerHTML=historyRows.slice(0,8).join('');$('#log').scrollTop=0
}
function modal(title,html,confirm=false){
 $('#modalTitle').textContent=title;$('#inside').innerHTML=html;$('#confirm').hidden=!confirm;
 review=confirm; $('#modal').showModal(); $('#close').focus()
}
function closeModal(){if(waiting)return;$('#modal').close();if(review){review=false;request({kind:'cancel'})}}
$('#back').onclick=$('#close').onclick=closeModal;
$('#modal').oncancel=e=>{e.preventDefault();closeModal()};
function post(o){window.webkit.messageHandlers.nero.postMessage(o)}
function request(req){
 if(waiting)return Promise.reject(Error("上一条指令尚未完成"));
 lastRequest=req.kind;waiting=true;document.body.classList.add('busy');$('main').inert=true;$('header').inert=true;
 $('#status').textContent=req.kind==='start'?'载入双臂模型…':req.kind==='execute'?'执行中，请等待反馈。退出不能撤回运动目标。':'正在处理…';
 return new Promise(resolve=>{resolveRequest=resolve;post(req)})
}
function renderMount(enabled){
 state.mountCorrected=enabled===true;
 $('#mount').setAttribute('aria-pressed',String(state.mountCorrected));
 $('#mountDetail').textContent=state.mountCorrected?'仅预览 · 估计 −90°':'仅预览 · 关闭'
}
window.receive=r=>{
 waiting=false;document.body.classList.remove('busy');$('main').inert=false;$('header').inert=false;
 renderMount(r.mount_corrected);
 state.arms=r.arms;state.live=r.live;state.view=r.view;if(r.limits)state.limits=r.limits;
 if('image' in r){$('#model').hidden=!r.image;$('#empty').hidden=!!r.image;if(r.image)$('#model').src='data:image/png;base64,'+r.image}
 if(r.renderError){$('#empty').textContent='模型未加载 · 仍可读取数据';log(r.renderError,true)}
 else $('#empty').textContent='请读取双臂，获取姿态快照';
 if(r.message||r.error)log(r.error||r.message,!!r.error,r.command||(staged?.command??""));
 if(lastRequest==='view'||lastRequest==='mount')mark('view',state.view);
 else if(lastRequest==='cancel')staged=null;
 else if(!r.preview&&!r.error)render();
 else if(r.error){renderCards();if(!current())render()}
 const attached=r.usb?.label||Object.values(r.arms)[0]?.usb_label;
 $('#status').textContent=r.live?(attached?attached+' · 反馈为采样快照，非持续连接':'请检查 USB 或读取双臂'):'开源示例 · 离线演练 · 不访问 USB 或 CAN';
 resolveRequest(r)
};
function renderCards(){
 $('#pair').innerHTML=Object.entries(sides).map(([side,label])=>{
 const d=state.arms[side], enabled=d?.bits.reduce((a,b)=>a+b,0);
 const tag=d?(d.singular?'奇异点':d.state):'未读取';
 const summary=d?'<span>'+(state.live?'CAN 快照':'模拟反馈')+'</span><span>'+enabled+'/7 已使能</span><span>秩 '+d.rank+'/6</span>':'等待 CAN 反馈';
 return '<article class="card"><div class="bar"><button data-select="'+side+'"><span class="dot '+side+'"></span>'+label+'</button><span class="label '+(!d?'off':d.code.slice(2,4)!=='00'?'caution':'')+'">'+tag+'</span></div><div class="summary">'+summary+'</div><div class="angles">'+Array.from({length:7},(_,i)=>'<div><small>J'+(i+1)+'</small><b>'+(d?number(d.q[i])+'°':'—')+'</b></div>').join('')+'<button class="info" data-info="'+side+'">详情 ↗</button></div><div class="stamp"><span>'+(state.live?(d?'SN '+d.serial.slice(0,8):'等待采样'):'NERO  ·  7 轴')+'</span><span>'+(d?d.time:'—')+'</span></div></article>'
 }).join('');
 $$('[data-select]').forEach(b=>b.onclick=()=>selectSide(b.dataset.select));
 $$('[data-info]').forEach(b=>b.onclick=()=>showInfo(b.dataset.info))
}
function showInfo(side){
 const d=state.arms[side];
 if(!d){modal(sides[side]+' · 未读取','点击「读取双臂」获取两侧反馈，或选中该臂后点击「读状态」。');return}
 const data=[d.detail,(state.live?d.usb_label+' · USB '+d.usb_location+'\nSN '+d.serial:'离线模型')+'　'+d.time,'状态帧 '+d.code,'使能位　'+d.bits.join('  '),'速度 rad/s　'+(d.velocity?d.velocity.map(v=>number(v)).join('  '):'未采集'),
 '法兰 '+(d.measured?'反馈':'正解')+' XYZ (mm) / RPY (°)\n'+d.pose.map(v=>number(v,2)).join('   '),
 '模型雅可比秩 '+d.rank+'/6，主控'+(d.singular?'报告奇异点。':'未报告奇异点。')+'模型满秩也可能接近奇异点。'];
 if(state.mountCorrected&&side==='left')data.push('三维预览已应用估计的左肩安装修正（−90°）。上方读数仍使用原单臂坐标。');
 if(d.version)data.push('软件版本 '+d.version);
 modal(sides[side]+' · '+(state.live?'状态快照':'离线状态'),safe(data.join('\n\n')))
}
function setRate(v){state.rate[state.side]=v;$('#rate').value=v;$('#slider').value=v}
function getRate(){const n=numInput($('#rate'));if(!Number.isInteger(n)||n<1||n>100)throw Error('上位机速度请填写 1 到 100 的整数');return n}
$('#slider').oninput=e=>setRate(+e.target.value);
$('#rate').onchange=()=>{try{setRate(getRate())}catch(e){log(e.message,true);setRate(state.rate[state.side])}};
function selectSide(s){state.side=s;render()}
function render(){
 const d=current(), enabled=d&&d.bits.every(Boolean);
 document.body.classList.toggle('live',state.live);document.body.classList.toggle('rightArm',state.side==='right');
 $('#warning').hidden=!state.live;$('#usb').hidden=!state.live;
 mark('mode',state.live?'live':'sim');mark('side',state.side);mark('view',state.view);mark('tab',state.tab);
 $('#source').textContent=state.live?'角度快照 · 未标定':'离线模型';
 $('#drive').innerHTML=icon('power')+(enabled?'下使能':'上使能');$('#drive').classList.toggle('enable',!enabled);
 $('#drive').disabled=!d||(!enabled&&d.bits.some(Boolean));
 renderCards();setRate(state.rate[state.side]);
 const pos=state.tab==='position',txt=state.tab==='text';
 $('#send span').textContent=txt?'解析指令':(state.live?'核对':'演练')+(pos?'位置目标':'关节目标');
 $('#send').disabled=!txt&&(!enabled||pos&&(d.singular||d.rank<6));
 $('#zero').disabled=!enabled||d.singular;$('#initial').disabled=!enabled;
 if(txt){textPanel();return}
 if(!d){$('#content').innerHTML='<div class="spot">尚未读取'+sides[state.side]+'。<br>点击「读取双臂」获取两侧快照，或使用「读状态」单独读取。读取会参与 CAN 应答，不发运动指令。</div>';return}
 if(pos)positionPanel(d);else jointPanel(d)
}
function jointPanel(d){
 $('#content').innerHTML='<div class="step"><div>单次调整<div class="switch">'+[.1,1,5].map(v=>'<button data-step="'+v+'">'+v+'°</button>').join('')+'</div></div><button class="flat" id="reset">恢复当前值</button></div>'+
 '<div class="row caption"><span>轴</span><span>当前角度</span><span>关节范围</span><span>目标角度 (°)</span></div>'+
 d.q.map((q,i)=>{
  const [a,b]=state.limits[i],zero=-100*a/(b-a),x=100*(q-a)/(b-a);
  return '<div class="row"><strong>J'+(i+1)+'</strong><span class="qvalue">'+number(q)+'°</span><div class="scale" title="'+a+'° 至 '+b+'°" style="--zero:'+zero+'%"><b style="left:'+Math.min(zero,x)+'%;width:'+Math.abs(x-zero)+'%"></b><i style="left:'+x+'%"></i></div><div class="adjust"><button aria-label="减少 J'+(i+1)+'" data-minus="'+i+'">−</button><input class="goal" aria-label="J'+(i+1)+' 目标角" type="number" step=".001" min="'+a+'" max="'+b+'" value="'+q+'"><button aria-label="增加 J'+(i+1)+'" data-plus="'+i+'">+</button></div></div>'
 }).join('');
 mark('step',String(state.step));$$('[data-step]').forEach(b=>b.onclick=()=>{state.step=+b.dataset.step;mark('step',b.dataset.step)});
 $('#reset').onclick=()=>jointPanel(d);
 $$('.goal').forEach((e,i)=>{
   const update=()=>e.parentNode.classList.toggle('changed',e.valueAsNumber!==d.q[i]);
   e.oninput=()=>{e.dataset.absolute='yes';update()};
   function inc(sign){try{let v=Math.round((numInput(e)+sign*state.step)*1000)/1000;
    if(v<+e.min||v>+e.max) throw Error('目标超出 J'+(i+1)+' 的关节范围');e.value=v;update()}catch(x){log(x.message,true)}}
   e.previousElementSibling.onclick=()=>inc(-1);e.nextElementSibling.onclick=()=>inc(1)
 })
}
function positionPanel(d){
 const fields=(list,start)=>'<div class="fields">'+list.map((n,i)=>'<label>'+n+'<input type="number" step=".001" class="xyz" value="'+(state.relative?0:d.pose[start+i])+'"></label>').join('')+'</div>';
 $('#content').innerHTML='<div class="step"><div class="switch"><button id="rel" class="'+(state.relative?'on':'')+'">相对位移</button><button id="abs" class="'+(!state.relative?'on':'')+'">绝对位置</button></div><span class="muted">单臂基座坐标系</span></div>'+
 '<div class="spot">当前法兰 · '+(d.measured?'反馈':'正运动学估算')+'<div class="mono">XYZ　'+d.pose.slice(0,3).join('　')+' mm<br>RPY　'+d.pose.slice(3).join('　')+' °</div></div>'+
 fields(['X (mm)','Y (mm)','Z (mm)'],0)+(state.relative?'':fields(['Roll (°)','Pitch (°)','Yaw (°)'],3))+
 '<p class="muted">'+(state.relative?'保持原姿态。':'使用指定姿态。')+'本地逆解后提交关节目标，不保证末端直线运动。</p>'+
 ((d.singular||d.rank<6)?'<p class="spot bad">姿态奇异，位置控制不可用。请核对关节状态。</p>':'');
 $('#rel').onclick=()=>{state.relative=true;positionPanel(d)};$('#abs').onclick=()=>{state.relative=false;positionPanel(d)}
}
function command(name,params=''){return 'python3 实机/nero_'+name+'.py --arm '+state.side+(params?' '+params:'')}
function motion(name,params=''){return command('ctrl_'+name, (params?params+' ':'')+'--percent '+getRate())}
function textPanel(){
 const rows=[['读取本臂软件版本',command('read_firmware')],['J1 增加 1°',motion('move_j','--joint 1 --delta-deg 1')],['法兰沿 X 增加 1 mm',motion('move_p','--delta-mm 1 0 0')]];
 $('#content').innerHTML='<div class="step"><b>输入单条终端命令</b><span class="muted">仅解析项目指令，不运行 Shell</span></div><textarea id="cmd" spellcheck="false" aria-label="命令"></textarea><div class="muted">填入示例 · 运动速度以命令中的 --percent 为准</div>'+
 rows.map(([n],i)=>'<button class="snippet" data-snippet="'+i+'">'+icon('code')+n+'</button>').join('');
 $('#cmd').value=rows[0][1];$$('[data-snippet]').forEach(b=>b.onclick=()=>$('#cmd').value=rows[+b.dataset.snippet][1])
}
async function submit(line){
 if(waiting)return;
 const r=await request({kind:'command',side:state.side,line});
 if(r.error){modal("指令未完成",safe(r.error));return}
 if(!r.preview)return;
 const p=r.preview;
 staged=p;
 let info='<pre>'+safe(p.command)+'</pre>';
 if(state.live&&p.rest_check)info+='<p><b>发令前停稳复核</b>　单次小幅速度波动会触发至少 0.5 秒的七轴零速检查。检查通过后本次确认仍有效，可能稍后起动。再次波动或超时则取消，不会自动重发。</p>';
 if(p.q)info+='<p>预估目标 J1–J7 (°)　'+p.q.join('　')+'</p><p>SDK '+p.percent+'% · '+(p.trial?'短程试走':'完整目标')+'。实际目标由发送时的反馈计算。</p>';
 if(state.live)info+='<p class="bad">'+({enable:'使能可能松闸并持续带力矩。',disable:'失能可能立即掉落。必须已静止并有独立机械承托，严禁用手托接。',zero:'零位可能平举至奇异点，检查整个扫掠区域。'}[p.action]||'本次运动未进行碰撞检测，请核实全程净空。')+'确认人员已隔离，独立急停有效。退出界面不能停止已提交的运动。</p>';
 else info+='<p>仅改变离线关节模型，不访问设备。</p>';
 $('#commit').textContent=state.live?'提交给'+sides[p.side]:'执行演练';
 modal((state.live?'真机':'离线')+' · '+sides[p.side]+' · '+actions[p.action],info,true)
}
$('#commit').onclick=async()=>{
 if(!review||waiting)return;
 review=false;$('#modal').close();
 const r=await request({kind:'execute'});staged=null;
 if(r.error)modal(/^(左臂|右臂).+指令未发送。/.test(r.error)?"指令未发送":"操作未确认",safe(r.error))
};
$('#send').onclick=()=>{
 try{
 if(state.tab==='text')return submit($('#cmd').value.trim());
 if(state.tab==='position'){
   const a=$$('.xyz').map(numInput);
   return submit(motion("move_p",state.relative?'--delta-mm '+a.join(' '):'--xyz-mm '+a.slice(0,3).join(' ')+' --rpy-deg '+a.slice(3).join(' ')))
 }
 const qs=$$('.goal').map(numInput), old=current().q, changed=qs.map((v,i)=>v!==old[i]?i:-1).filter(i=>i>=0);
 if(!changed.length)throw Error("请先用 − / + 调整关节或输入目标角度");
 const i=changed[0];
 return submit(motion('move_j',changed.length===1?'--joint '+(i+1)+($$('.goal')[i].dataset.absolute?' --deg '+qs[i]:' --delta-deg '+number(qs[i]-old[i])):'--joints '+qs.join(' ')))
 }catch(e){log(e.message,true)}
};
$('#initial').onclick=()=>submit(motion('go_initial'));
$('#zero').onclick=()=>submit(motion('go_zero'));
$('#drive').onclick=()=>submit(command(current().bits.every(Boolean)?'ctrl_disable':'ctrl_enable'));
function usbDialog(usb){
 const rows=usb.ports.map(p=>'<tr><th>'+safe(p.name)+'</th><td>'+safe(p.serial)+'</td><td>'+safe(p.path)+'</td></tr>').join('');
 return '<p>'+safe(usb.label)+' · 三路 USB 均匹配</p><table class="usbTable"><thead><tr><th>设备</th><th>转接器序列号</th><th>端口</th></tr></thead><tbody>'+rows+'</tbody></table><p class="muted">本次只检查系统 USB 记录，未打开 CAN。关节反馈请点「读取双臂」。</p>'
}
$('#usb').onclick=async()=>{
 if(!state.live||waiting)return;
 const r=await request({kind:'usb'});
 if(r.error)modal("USB 检查未通过",safe(r.error));
 else modal("USB 连接检查",usbDialog(r.usb))
};
$('#read').onclick=()=>submit("python3 实机/nero_read_status.py");
$('#refresh').onclick=()=>submit(command('read_status'));
$('#clear').onclick=()=>{historyRows.splice(0);$('#log').textContent=''};
$('#history').onclick=()=>modal('本次操作记录',historyRows.join('')||'本次暂无操作');
$('#help').onclick=()=>modal("使用说明",'<b>离线演练</b>\n根据关节目标计算静态姿态，不模拟惯性、碰撞或制动。\n\n<b>左肩显示修正</b>\n根据实机下垂姿态估计，绕蓝色左臂安装座的局部 Z 轴旋转 −90°。再次点按恢复原图。只改变三维预览，不改关节角、法兰坐标或指令，不会使机械臂运动。未完成安装标定。\n\n<b>真机操控</b>\n「检查 USB」只核对三路转接器，公开版使用两套示例绑定。「读取双臂」会自动核对接法，参与 CAN 应答。反馈为带时间的快照。选择一侧，核对驱动状态和运动空间后操作。读取也会应答 ACK。\n\n<b>关节与位置</b>\n调整框内的数字只修改目标。单轴按钮按实测起点增减，手填单轴和七轴为绝对角。位置指单臂基座系下的法兰。回初始位为 J2 至 J5 各 2°，与回零不同。\n\n<b>安全</b>\n发生异常时使用整机独立急停。不要用程序退出替代停机。失能前须有机械承托。');
$$('[data-side]').forEach(b=>b.onclick=()=>selectSide(b.dataset.side));
$$('[data-tab]').forEach(b=>b.onclick=()=>{state.tab=b.dataset.tab;render()});
$('#mount').onclick=async()=>{
 if(waiting||review)return;
 const r=await request({kind:'mount',enabled:!state.mountCorrected});
 if(r.error||r.renderError)modal('无法更新姿态预览',safe(r.error||r.renderError))
};
$$('[data-view]').forEach(b=>b.onclick=()=>request({kind:'view',view:b.dataset.view}));
$$('[data-mode]').forEach(b=>b.onclick=()=>{
 const m=b.dataset.mode;if(state.live===(m==='live'))return;
 state.tab='joint';state.rate={left:1,right:1};request({kind:'mode',mode:m})
});
async function exercise(){
 const delay=ms=>new Promise(res=>setTimeout(res,ms));
 const assert=(ok,name)=>{if(!ok)throw Error(name)};
 const click=async s=>{const el=$(s);assert(el&&!el.disabled,s);el.click();for(let i=0;waiting&&i<200;i++)await delay(50);await delay(25);assert(!waiting,'timeout '+s)};
 try{
   assert($('#usb').hidden&&!state.live,'offline start');
   const box=document.createElement('div');
   box.innerHTML=usbDialog({label:'多功能扩展坞',ports:[{name:'左臂',serial:'仅测试',path:'72100000'},{name:'右臂',serial:'仅测试',path:'72200000'},{name:'底盘',serial:'仅测试',path:'72300000'}]});
   assert(box.querySelectorAll('tbody tr').length===3&&box.textContent.includes('72200000')&&box.textContent.includes('未打开 CAN'),'USB dialog');
   assert($$('.goal').length===7&&$$('.angles b').length===14,'joints');
   assert($('#model').naturalWidth>0,'model');
   const a=state.arms.left.q[0], b=state.arms.right.q[0];
   const original=$('#model').src, raw=JSON.stringify(state.arms);
   assert($('#mount').getAttribute('aria-pressed')==='false','original view');
   await click('#mount');
   assert(state.mountCorrected&&$('#mount').getAttribute('aria-pressed')==='true'&&$('#model').src!==original,'corrected model');
   assert(JSON.stringify(state.arms)===raw&&$('#mountDetail').textContent.includes('−90°'),'raw feedback unchanged');
   const corrected=$('#model').src;
   await click('[data-view="front"]');assert(state.mountCorrected&&$('#model').src!==corrected,'changed view');
   await click('[data-view="iso"]');assert(state.mountCorrected&&$('#model').src===corrected,'corrected cache key');
   await click('#mount');assert($('#model').src===original&&!state.mountCorrected,'exact restore');
   await click('[data-plus="0"]');await click('#send');assert(review&&staged.q[0]===a+1,'preview');
   await click('#commit');assert(current().q[0]===a+1&&state.arms.right.q[0]===b,'single joint');
   $('.goal').value=2;$('.goal').dispatchEvent(new Event('input'));
   await click('#mount');assert($('.goal').valueAsNumber===2&&state.mountCorrected,'preserve typed goal');
   await click('#mount');assert($('.goal').valueAsNumber===2,'preserve restored goal');
   await click('[data-view="front"]');await click('#send');
   assert(staged.command.includes('--deg 2')&&staged.q[0]===2,'absolute');await click('#back');
   await click('[data-side="right"]');await click('[data-tab="position"]');
   $('.xyz').value=1;await click('#send');assert(review,'position');await click('#commit');
   await click('[data-tab="text"]');await click('[data-snippet="1"]');await click('#send');assert(review,'text');await click('#back');
   await click('#drive');await click('#commit');assert(current().bits.every(x=>!x),'disable');
   await click('#drive');await click('#commit');assert(current().bits.every(Boolean),'enable');
   await click('#zero');await click('#commit');assert(current().singular,'zero');
   await click('#initial');await click('#commit');assert(!current().singular,'initial');
   await click('#read');assert(!state.live,'live changed');post({kind:'finished',result:'UI PASS'})
 }catch(e){post({kind:'finished',result:String(e)+' '+e.stack})}
}
request({kind:"start"}).then(()=>{if(window.selfTesting)setTimeout(()=>post({kind:"capture"}),1200)});
