// Offscreen CPU rasterizer for metre-scale CAD previews. No window / GL calls.
#include <algorithm>
#include <cmath>
#include <vector>

namespace {
using std::min;
using std::max;
using std::vector;
struct V {
    float x=0,y=0,z=0;
    V operator+(V a) const { return {x+a.x,y+a.y,z+a.z}; }
    V operator-(V a) const { return {x-a.x,y-a.y,z-a.z}; }
    V operator*(float a) const { return {x*a,y*a,z*a}; }
    V& operator+=(V a){ *this=*this+a; return *this; }
};
struct Face {int i,j,k;};
float dot(V a,V b){return a.x*b.x+a.y*b.y+a.z*b.z;}
V cross(V a,V b){return {a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x};}
V unit(V a){return a*(1.f/std::sqrt(max(1e-28f,dot(a,a))));}
float sat(float x){return min(1.f,max(0.f,x));}

template<class F> void triangle(V a,V b,V c,int w,int h,F hit){
    V ab=b-a,ac=c-a;
    float det=ab.x*ac.y-ab.y*ac.x;
    if(std::abs(det)<1e-8f) return;
    int x0=int(max(0.f,min(float(w),std::ceil(min({a.x,b.x,c.x})-.5f))));
    int y0=int(max(0.f,min(float(h),std::ceil(min({a.y,b.y,c.y})-.5f))));
    int x1=int(min(float(w-1),max(-1.f,std::floor(max({a.x,b.x,c.x})-.5f))));
    int y1=int(min(float(h-1),max(-1.f,std::floor(max({a.y,b.y,c.y})-.5f))));
    if(x1<x0||y1<y0) return;
    float k=1/det;
    for(int y=y0;y<=y1;y++) for(int x=x0;x<=x1;x++){
        float dx=x+.5f-a.x,dy=y+.5f-a.y;
        float v=(dx*ac.y-dy*ac.x)*k, t=(dy*ab.x-dx*ab.y)*k, u=1-v-t;
        if(min({u,v,t})>=-1e-6f) hit(y*w+x,u,v,t);
    }
}

// Orthographic light projected onto z=0. The blurred silhouette affects
// only the floor. On the model the map is sampled with a slope bias.
struct Shadow {
    static constexpr int n=1024;
    vector<float> z, floor;
    V slope;
    float scale=0, ox=0, oy=0;
    V project(V p) const {
        return {(p.x-p.z*slope.x-ox)*scale,(p.y-p.z*slope.y-oy)*scale,p.z};
    }
    Shadow(const V* p,int nv,const Face* tris,int nt,V light):
        z(n*n,-10.f),floor(n*n),slope(light*(1.f/light.z)) {
        float lx=1e9f,ly=1e9f,hx=-1e9f,hy=-1e9f;
        for(int i=0;i<nv;i++){
            V s=p[i]-slope*p[i].z;
            lx=min(lx,s.x); ly=min(ly,s.y); hx=max(hx,s.x); hy=max(hy,s.y);
        }
        float size=max(hx-lx,hy-ly)+.32f;
        ox=(lx+hx-size)*.5f; oy=(ly+hy-size)*.5f; scale=n/size;
        vector<V> projected(nv);
        for(int i=0;i<nv;i++) projected[i]=project(p[i]);
        for(int i=0;i<nt;i++){
            auto t=tris[i];
            V a=projected[t.i],b=projected[t.j],c=projected[t.k];
            triangle(a,b,c,n,n,[&](int j,float u,float v,float w){
                z[j]=max(z[j],a.z*u+b.z*v+c.z*w);
            });
        }
        for(int i=0;i<n*n;i++) floor[i]=z[i]>-.001f ? 1.f : 0.f;
        // Three separable box convolutions approximate a Gaussian penumbra.
        int radius=std::clamp(int(scale*.024f),3,42);
        vector<float> tmp(n*n);
        for(int pass=0;pass<6;pass++){
            for(int y=0;y<n;y++){
                float sum=0;
                for(int x=-radius;x<n;x++){
                    if(x+radius<n) sum+=floor[y*n+x+radius];
                    if(x>radius) sum-=floor[y*n+x-radius-1];
                    if(x>=0) tmp[x*n+y]=sum/(2*radius+1);
                }
            }
            floor.swap(tmp);
        }
    }
    float ground(V p) const {
        V s=project(p);
        if(s.x<0||s.y<0||s.x>=n||s.y>=n) return 0;
        return floor[int(s.y)*n+int(s.x)];
    }
    float occlusion(V p,float nl) const {
        V s=project(p);
        if(s.x<2||s.y<2||s.x>=n-2||s.y>=n-2||nl<=0) return 0;
        float bias=(1.2f+2.f*(1.f-nl)/max(nl,.2f))/scale;
        int j=int(s.y)*n+int(s.x),hits=0;
        for(int y=-1;y<=1;y++) for(int x=-1;x<=1;x++)
            hits+=z[j+y*n+x]>s.z+bias;
        return hits/9.f;
    }
};

struct Sample {float depth=1e8f; V normal,color;};
struct Corner {V screen,normal;};

int draw(int width,int height,int nv,int nt,const V* p,const Face* faces,
         const V* rgb,const V* pose,unsigned char* out,float fov) {
    const V eye=pose[0],right=pose[1],down=pose[2]*-1.f,forward=pose[3]*-1.f;
    int aa=width*height>4000000 ? 1:2;
    int w=width*aa,h=height*aa;
    float f=.5f*h/std::tan(fov*.00872664626f);
    V light=unit(V{0,0,1.35f}-right*.52f+V{-forward.x,-forward.y,0}*.40f);
    V fill=unit(V{0,0,.25f}+right*.87f-forward*.4f);
    Shadow shadow(p,nv,faces,nt,light);
    vector<Sample> pixels(w*h);
    vector<V> cam(nv),normals(nv),faceNormals(nt);
    for(int i=0;i<nv;i++){
        V r=p[i]-eye;
        cam[i]={dot(right,r),dot(down,r),dot(forward,r)};
    }
    for(int i=0;i<nt;i++){
        Face a=faces[i];
        V n=unit(cross(p[a.j]-p[a.i],p[a.k]-p[a.i]));
        if(dot(n,eye-p[a.i])<0) n=n*-1;
        faceNormals[i]=n;
        normals[a.i]+=n; normals[a.j]+=n; normals[a.k]+=n;
    }
    for(auto& n:normals) n=unit(n);
    for(int i=0;i<nt;i++){
        Face a=faces[i];
        V fn=faceNormals[i];
        const float near=.003f;
        Corner pts[4];
        int ids[]={a.i,a.j,a.k},count=0;
        auto normal=[&](int id){return dot(normals[id],fn)>.79f ? normals[id]:fn;};
        for(int m=0;m<3;m++){
            int cur=ids[m],next=ids[(m+1)%3];
            V A=cam[cur],B=cam[next];
            if(A.z>=near) pts[count++]={A,normal(cur)};
            if((A.z>=near)!=(B.z>=near)){
                float u=(near-A.z)/(B.z-A.z);
                pts[count++]={A+(B-A)*u,normal(cur)*(1-u)+normal(next)*u};
            }
        }
        if(count<3) continue;
        for(int j=0;j<count;j++){
            V q=pts[j].screen;
            pts[j].screen={w*.5f+f*q.x/q.z,h*.5f+f*q.y/q.z,1.f/q.z};
        }
        for(int j=2;j<count;j++){
            Corner A=pts[0],B=pts[j-1],C=pts[j];
            triangle(A.screen,B.screen,C.screen,w,h,[&](int id,float u,float v,float t){
                u*=A.screen.z; v*=B.screen.z; t*=C.screen.z;
                float depth=1.f/(u+v+t);
                if(depth<pixels[id].depth)
                    pixels[id]={depth,unit(A.normal*u+B.normal*v+C.normal*t),rgb[i]};
            });
        }
    }
    auto shade=[&](int x,int y){
        int idx=y*w+x;
        const Sample& hit=pixels[idx];
        V ray=forward+right*((x+.5f-w*.5f)/f)+down*((y+.5f-h*.5f)/f);
        float ground=(ray.z<-.0001f && eye.z>0) ? -eye.z/ray.z:1e9f;
        if(hit.depth>1e7f || ground+.0001f<hit.depth){
            float s=float(y)/h;
            float a=(float(x)/w-.5f)*1.85f;
            float b=(s-.52f)*1.35f;
            float glow=std::exp(-2.1f*(a*a+b*b));
            V bg=V{18,28,44}+V{23,34,43}*glow;
            if(ground>40.f) return bg;
            V p0=eye+ray*ground;
            float g=0;
            for(float coord:{p0.x,p0.y}){
                float d=std::abs(coord-.25f*std::round(coord*4.f));
                float footprint=ground/f;
                float line=sat(1.1f-d/max(.0005f,footprint));
                g=max(g,line);
            }
            float fade=sat(1.6f-.15f*ground)*sat(-ray.z*5);
            float shade=shadow.ground(p0);
            float contact=std::exp(-7.f*(p0.x*p0.x+p0.y*p0.y));
            V floor=bg*(1.f+.25f*g-.51f*shade-.30f*contact);
            return bg*(1-fade)+floor*fade;
        }
        V n=hit.normal,view=unit(ray)*-1,p0=eye+ray*hit.depth;
        float nl=sat(dot(n,light)),nv0=sat(dot(n,view));
        float lit=1.f-.55f*shadow.occlusion(p0,nl);
        float spec=std::pow(sat(dot(n,unit(view+light))),35.f)*lit;
        float rim=std::pow(1.f-nv0,3.f);
        float ambient=0;
        for(int radius:{aa*2,aa*6,aa*13}){
            for(int dir:{-1,1}){
                for(int delta:{1,w}){
                    if(delta==1 && (x+dir*radius<0||x+dir*radius>=w)) continue;
                    int j=idx+dir*delta*radius;
                    if(j<0||j>=w*h) continue;
                    float dz=hit.depth-pixels[j].depth;
                    float scale=radius*hit.depth/f;
                    ambient+=sat(dz/scale-.6f)*sat(1.f-dz/.09f);
                }
            }
        }
        float ao=1-.032f*ambient;
        float k=.51f+.10f*n.z+.40f*nl*lit+.185f*sat(dot(n,fill))+.16f*nv0;
        V base=hit.color*(255*k);
        V shine=V{1,1.02f,1.06f}*(6.f+44.f*spec+22.f*rim);
        return (base+shine)*ao;
    };
    for(int y=0;y<height;y++) for(int x=0;x<width;x++){
        V sum;
        for(int j=0;j<aa;j++) for(int i=0;i<aa;i++) sum+=shade(aa*x+i,aa*y+j);
        for(float c:{sum.x,sum.y,sum.z}) *out++=(unsigned char)std::clamp(c/(aa*aa)+.5f,0.f,255.f);
    }
    return 0;
}
} // namespace

extern "C" int raster(int w,int h,int nv,int nt,const V* verts,const Face* tris,
                      const V* colors,const V* pose,unsigned char* rgb,float fovy) {
    try {return draw(w,h,nv,nt,verts,tris,colors,pose,rgb,fovy);}
    catch (...) {return 1;}
}
