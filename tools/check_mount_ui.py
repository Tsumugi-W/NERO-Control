"""Offline UI round trip with the example hanging pose. No live backend."""
import base64, json, sys, tempfile, shutil, subprocess, threading
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from console.controller import Console, _sim_card
from console.model import picture
from tests.test_mount import LEFT, RIGHT
app = root / "dist/NERO Control.app/Contents"
ui = app / "Resources/ui"
target = Path(sys.argv[1]).resolve()
panel = app / "Frameworks/native/NERO Panel"
sim = Console(allow_live=False)
sim.sim = {s: _sim_card(s, q, enabled=False) for s, q in (("left", LEFT), ("right", RIGHT))}
with tempfile.TemporaryDirectory() as tmp:
    folder=Path(tmp)/"ui"
    shutil.copytree(ui,folder)
    test=folder/"app.js"
    source=test.read_text()
    source=source[:source.index('async function exercise()')]+"""
let oldImage, oldState;
async function exercise(){
 const ok=!state.live&&state.mountCorrected&&oldImage!==$('#model').src
  && $('#mount').getAttribute('aria-pressed')==='true'
  && JSON.stringify(state.arms)===oldState && $('#model').naturalWidth===1200
  && $('#mountDetail').textContent.includes('−90°');
 post({kind:'finished',result:ok?'UI PASS':'mount UI failed'})
}
async function fixture(){
 await request({kind:'start'});
 oldImage=$('#model').src;oldState=JSON.stringify(state.arms);
 await $('#mount').onclick();
 $('#source').textContent='合成示例 · 未标定';
 $('#status').textContent='离线回放 · 合成示例 · 未连接设备';
 setTimeout(()=>post({kind:'capture'}),450)
}
fixture()
"""
    test.write_text(source)
    with subprocess.Popen([str(panel),str(folder/"index.html"),str(target)],stdin=subprocess.PIPE,
              stdout=subprocess.PIPE,text=True,encoding="utf-8") as child:
        timer=threading.Timer(20,child.kill)
        timer.start()
        try:
            seen=[]
            for line in child.stdout:
                req=json.loads(line)
                seen.append(req["kind"])
                if req["kind"] not in ("start","mount"):
                    raise AssertionError("no other commands allowed")
                result=sim.handle(req)
                frame=picture(LEFT,RIGHT,sim.view,sim.mount_corrected)
                result.update(live=False,arms=sim.arms,view=sim.view,mount_corrected=sim.mount_corrected,
                              image=base64.b64encode(frame).decode("ascii"))
                child.stdin.write(json.dumps(result)+"\n")
                child.stdin.flush()
            assert child.wait()==0 and target.is_file()
            assert seen==["start","mount"] and sim.mount_corrected
            print("MOUNT WEBKIT OFFLINE PASS")
        finally:
            timer.cancel()
