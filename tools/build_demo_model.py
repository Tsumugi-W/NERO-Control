"""Generate the generic, display-only dual NERO stand. No site CAD or robot I/O.

The arm chain uses the public NERO local axes. Mounts, fingertips and pedestal
are illustrative. MuJoCo runs forward kinematics only.
"""
from pathlib import Path
from xml.etree import ElementTree as ET
from math import pi

def strings(v):
    return " ".join(f"{x:.12g}" for x in v)

def box_vertices(size,trim):
    x,y,z=(d/2 for d in size)
    pts=[]
    for h in (-z,z):
        for a,b in ((x-trim,y),(-x+trim,y),(-x,y-trim),(-x,-y+trim),
                    (-x+trim,-y),(x-trim,-y),(x,-y+trim),(x,y-trim)):
            pts.extend((a,b,h))
    return strings(pts)

def build():
    root=ET.Element("mujoco",model="Dual NERO display stand")
    sub=ET.SubElement
    sub(root,"compiler",angle="radian",autolimits="true")
    asset=sub(root,"asset")
    for name in ["base_link",*(f"link{i}" for i in range(1,8))]:
        sub(asset,"mesh",name=name,file=f"../vendor/nero/meshes/{name}.stl",inertia="shell")
    # Convex chamfered blocks are generic mockups generated in metres.
    for name,size,r in [
            ("chassis",(.42,.38,.095),.04),("foot",(.39,.36,.055),.035),
            ("mast",(.142,.125,1.12),.014),("track",(.095,.02,.99),.007),
            ("carrier",(.26,.135,.104),.017),("collar",(.16,.14,.10),.015),
            ("wrist",(.038,.047,.032),.006),("gripper",(.066,.075,.062),.009),
            ("jaw",(.087,.019,.014),.003),
            ("pad",(.033,.02,.004),.001)]:
        sub(asset,"mesh",name=name,vertex=box_vertices(size,r))
    def body(parent,name,pos=(0,0,0),quat=(1,0,0,0)):
        return sub(parent,"body",name=name,pos=strings(pos),quat=strings(quat))
    def visual(parent,name,pos=(0,0,0)):
        sub(parent,"geom",type="mesh",mesh=name,pos=strings(pos),group="1",
            contype="0",conaffinity="0",density="500",rgba=".47 .53 .6 1")
    world=sub(root,"worldbody")
    sub(world,"camera",name="overview",pos="0 3 1",fovy="24")
    visual(world,"foot",(0,0,.03))
    visual(world,"chassis",(0,0,.10))
    visual(world,"mast",(0,0,.708))
    visual(world,"track",(0,.063,.705))
    visual(world,"collar",(0,0,1.26))
    visual(world,"carrier",(0,.107,1.32))
    # Local frames of NERO's seven rotary joints.
    h=2**-.5
    flip=(0,0,-h,h)
    turn=(.5,.5,.5,-.5)
    links=[((0,0,.138),(1,0,0,0),(-2.70526,2.70526)),
           ((0,0,0),turn,(-1.74,1.74)),
           ((0,-.31,0),flip,(-2.75,2.75)),
           ((0,0,0),flip,(-1.01,2.14)),
           ((0,-.27001,0),(.5,.5,-.5,.5),(-2.75,2.75)),
           ((0,0,0),(.5,.5,-.5,.5),(-.7330383,.8726646)),
           ((0,-.0235,0),(h,h,0,0),(-pi/2,pi/2))]
    for side,x,quat in (("left",-.13,(h,0,-h,0)),("right",.13,(0,h,0,h))):
        node=body(world,side+"_base_link",(x,.107,1.32),quat)
        visual(node,"base_link")
        for j,(pos,rot,limits) in enumerate(links,1):
            node=body(node,f"{side}_link{j}",pos,rot)
            sub(node,"joint",name=f"{side}_joint{j}",type="hinge",axis="0 0 1",
                range=strings(limits),ref=str(pi/2 if j==2 else 0))
            visual(node,f"link{j}")
        sub(node,"site",name=side+"_tcp",pos=".175 0 -.024",size=".002",group="4")
        visual(node,"wrist",(.026,0,-.022))
        visual(node,"gripper",(.068,0,-.024))
        for label,sign in (("positive",1),("negative",-1)):
            jaw=body(node,side+"_"+label,(.14,0,-.024+.009*sign))
            sub(jaw,"joint",name=f"{side}_{label}_slide",type="slide",axis=strings((0,0,sign)),range="0 .05")
            visual(jaw,"jaw")
            visual(jaw,"pad",(.026,0,-.008*sign))
    ET.indent(root,space="  ")
    return ET.tostring(root,encoding="unicode")+"\n"

if __name__=="__main__":
    (Path(__file__).resolve().parents[1]/"models"/"dual_nero.xml").write_text(build())
