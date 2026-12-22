"""Test the real WebKit panel against synthetic USB bindings. No live commands allowed."""
import json, sys, tempfile, shutil, subprocess, threading
from pathlib import Path
from unittest.mock import patch
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from console.controller import Console,op
app=root/"dist/NERO Control.app/Contents"
ui=app/"Resources/ui"
target=Path(sys.argv[1]).resolve()
panel=app/"Frameworks/native/NERO Panel"
sim=Console(allow_live=True)
fixture={"DEAD00000000000000000001":"72100000",
         "DEAD00000000000000000002":"72200000",
         "DEAD00000000000000000003":"72300000"}
with tempfile.TemporaryDirectory() as tmp:
    folder=Path(tmp)/"ui"
    shutil.copytree(ui,folder)
    test=folder/"app.js"
    source=test.read_text()
    source=source[:source.index('async function exercise()')]+"""
async function exercise(){
  const ok=$('#modal').open && $('#inside').textContent.includes('多功能扩展坞')
    && $('#inside').textContent.includes('未打开 CAN') && $('#inside').querySelectorAll('tbody tr').length===3
    && !$('#usb').hidden && !Object.keys(state.arms).length
    && $('#drive').disabled && $('#send').disabled && $('#initial').disabled && $('#zero').disabled;
  post({kind:'finished',result:ok?'UI PASS':'USB interface test failed'});
}
async function launchFixture(){
  await request({kind:'start'});
  $('#warning').textContent='离线界面测试 · 端口来自合成示例 · 未连接设备';
  await request({kind:'mode',mode:'live'});
  await $('#usb').onclick();
  $('#modalTitle').textContent='USB 连接检查 · 离线测试';
  setTimeout(()=>post({kind:'capture'}),400)
}
launchFixture()
"""
    test.write_text(source)
    with (patch.object(op.devices,"scan",return_value=fixture) as scan,
          patch.object(op,"foreground",return_value=True),
          patch.object(op.monitor,"capture",side_effect=AssertionError("no CAN")),
          patch.object(op,"build",side_effect=AssertionError("no native transport")),
          subprocess.Popen([str(panel),str(folder/"index.html"),str(target)],stdin=subprocess.PIPE,
              stdout=subprocess.PIPE,text=True,encoding="utf-8") as child):
        timer=threading.Timer(18,child.kill)
        timer.start()
        try:
            seen=[]
            for line in child.stdout:
                req=json.loads(line)
                seen.append(req["kind"])
                if req["kind"] not in ("start","mode","usb"):
                    raise AssertionError("no operator command allowed")
                result=sim.handle(req)
                result.update(live=sim.live,arms=sim.arms,view=sim.view,image=None)
                child.stdin.write(json.dumps(result)+"\n")
                child.stdin.flush()
            assert child.wait()==0 and target.is_file()
            assert seen==["start","mode","usb"] and scan.call_count==1
            print("USB WEBKIT OFFLINE PASS")
        finally:
            timer.cancel()
