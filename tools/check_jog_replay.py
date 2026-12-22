"""Read archived pre-control records only, never opens hardware. Synthetic tails are explicit."""
import sys,json,re,struct,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tests.rest_inputs import Memory, GuardProbe, VERSION_WIRE, FRAME
def packets(summary):
    doc=json.loads(summary.read_text())
    assert doc["transaction"]["control_tx_attempts"]==0 and doc["side"]=="left"
    assert doc["request"]["kind"]=="delta" and doc["selected_percent"]==1
    rows=[x.split() for x in summary.with_suffix(".usb").read_text().splitlines()]
    assert [bytes.fromhex(p) for kind,t,p in rows if kind=="usb"]==[VERSION_WIRE]
    t0=float(rows[0][1])
    seq=[(1+float(t)-t0,bytes.fromhex(p)) for kind,t,p in rows if kind=="in"]
    # Rejected native frame was written only to the JSON error field. Its exact
    # timestamp is absent, so test multiple possible placements independently.
    buf=bytes.fromhex(re.search(r'拒收帧=([0-9a-f]{40})',doc["error"]).group(1))
    assert FRAME.unpack(buf)[1]==0x253
    return seq,buf,doc["phase"]=="meter"
def replay(tmp,src):
    seq,pulse,meter=packets(src)
    val=struct.unpack_from(">h",pulse,12)[0]
    print(f'{src.stem.split("-")[4]} J3={val} mrad/s, {len(seq)} archived RX frames + last frame from JSON')
    for dt in (.00005,.00025,.001):
        for case,tail in (("truncated",False),("zero",True),("nonzero",True),("drift",True)):
            hist=seq+[(seq[-1][0]+dt,pulse)]
            def make(i,n):
                if case=="nonzero" and i==8:return dict(velocity={3:1})
                if case=="drift" and i==8:return dict(q=(92000,90000,15004,2000,-3000,-18000,16000))
                return {}
            port=Memory(GuardProbe(tmp,meter),history=hist,make=make,tail=tail)
            session=port.session()
            try:
                if meter:session.execute(mode="meter")
                else:session.preflight() # Stop before any SDK mode change or target.
                outcome="proof"
            except Exception as exc:
                outcome=str(exc)
            proof=session.report.get("rest_review",{})
            assert len(port.writes)==1 and port.writes[0][1]==VERSION_WIRE
            assert port.spikes and not port.trace and proof["pulse_mrad_s"]==val,(dt,case,outcome,port.i,len(port.trace),proof)
            assert (outcome=="proof")==proof["completed"]==(case=="zero"),(dt,case,outcome,proof)
            if case=="zero": assert proof["observed_ms"]>=500 and port.guard.state()==2
            if case=="drift": assert outcome=="native 34"
            if case=="nonzero": assert outcome=="native 31"
            if case=="truncated": assert outcome=="end of archived feedback"
            print(f'  assumed final gap {dt*1000:.2f}ms | tail {case:9s} | {outcome} | proof={proof["observed_ms"]} ms | control writes=0')
if __name__=="__main__":
    if len(sys.argv)<2:raise SystemExit("Supply archived .json paths with companion .usb files")
    with tempfile.TemporaryDirectory() as tmp:
        for name in sys.argv[1:]:replay(tmp,Path(name))
    print("OFFLINE REPLAY PASS. No post-pulse real feedback recorded. Synthetic continuations only.")
