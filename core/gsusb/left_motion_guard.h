// Independent native checks. Never combine this profile with the enable profile.
// The meter can only query firmware. The terminal SDK profile admits one
// percentage, one mode change and one position group. The legacy commissioning
// profile remains separate. Each build binds exactly one destination.
#if !defined(NERO_LEFT_V121) || defined(NERO_LEFT_VERIFY_ONLY) || defined(STUDIO_NERO_QUERY)
#error Invalid motion profile
#endif
_Static_assert(BENCH_LOCATION==NERO_PORT_LOCATION && RATE==1000000,"wrong arm binding");
#if defined(NERO_PLAN_TARGET) && (!defined(NERO_OPERATOR_V121) || defined(NERO_METER_ONLY))
#error Target binding only allowed for the local operator motion build
#endif
#if defined(NERO_DIRECT_JOINT) && (!defined(NERO_OPERATOR_V121) || (!defined(NERO_SDK_PERCENT) && !defined(NERO_METER_ONLY)))
#error Direct joint policy applies only to the terminal SDK and its baseline
#endif
#ifdef NERO_LEFT_DELTA_OBSERVE
#if defined(NERO_SDK_PERCENT) && NERO_SDK_PERCENT != 1
#error Only the low-speed single-joint incremental profile is eligible
#endif
#if !defined(NERO_DIRECT_JOINT) || defined(NERO_RIGHT_BENCH) || defined(NERO_LEFT_TRIAL)
#error Passive requalification is confined to the left incremental jog and its meter
#endif
#endif
#ifdef NERO_SDK_PERCENT
#if !defined(NERO_OPERATOR_V121) || !defined(NERO_PLAN_TARGET) || defined(NERO_METER_ONLY) || defined(NERO_STEP_CAP) || defined(NERO_MIN_US)
#error Invalid terminal SDK profile
#endif
_Static_assert(NERO_SDK_PERCENT>=0 && NERO_SDK_PERCENT<=100,"invalid SDK percentage");
#else
#ifndef NERO_PLAN_TARGET
#define NERO_PLAN_TARGET 0,0,0,0,0,0,0
#define NERO_MIN_US 50000
#define NERO_STEP_CAP 40
#endif
_Static_assert(NERO_STEP_CAP>=1 && NERO_STEP_CAP<=40,"bad step cap");
_Static_assert(NERO_MIN_US>=50000 && NERO_MIN_US<=200000,"bad period");
#endif
static const int destination[]={NERO_PLAN_TARGET};
_Static_assert(sizeof(destination)/sizeof(int)==7,"incomplete target");
static const int lo[]={-154,-99,-157,-57,-157,-41,-89},hi[]={154,99,157,122,157,49,89};
#if defined(NERO_SDK_PERCENT) && (defined(NERO_BOUNDED_MOVE) != defined(NERO_LEFT_TRIAL))
enum { motionBudget = 1 };
#elif defined(NERO_SDK_PERCENT)
#error Select a single SDK motion profile
#elif (defined(LEFT_DRIVE_FIXTURE) || defined(NERO_BOUNDED_MOVE)) && !defined(NERO_LEFT_TRIAL) && !defined(NERO_METER_ONLY)
enum { motionBudget = 6000 };
#elif defined(NERO_LEFT_TRIAL) && !defined(NERO_METER_ONLY)
enum { motionBudget = 3 };
#elif defined(NERO_METER_ONLY) && !defined(NERO_LEFT_TRIAL)
enum { motionBudget = 0 };
#else
#error A physical build requires exactly one commissioning profile
#endif

static const uint8_t mq[20]={0,0,0,0,0xaf,4,0,0,1,0,0,0,1};
static const uint8_t mr[20]={255,255,255,255,0xaf,4,0,0,8,0,0,0,NERO_REPLY_BYTES};
typedef struct {
    BOOL active,reply,moving;
    uint8_t echo[4][20];
    unsigned pending,mask,reason,nonzero;
    int q[7],origin[7],goal[7];
    double received[19],started,step,queued,quietAfter;
#ifdef NERO_LEFT_DELTA_OBSERVE
    BOOL pulse,verified;
    double verifyBy,zeroSince;
    unsigned newMask;
    int restMin[7],restMax[7];
#endif
} LeftEvidence;

static int motionValue(const uint8_t *p){
    uint32_t n; memcpy(&n,p,4);return (int32_t)ntohl(n);
}
static BOOL steadyEnough(LeftEvidence *e,double t){
#ifdef NERO_LEFT_DELTA_OBSERVE
    if(e->pulse && !e->verified)return NO;
#endif
    if(e->mask!=0x7ffff || t-e->started<.12 || e->moving || e->nonzero || t<e->quietAfter)return NO;
    for(int i=0;i<19;i++)if(t<e->received[i] || t-e->received[i]>(i>=12?.040:.020))return NO;
    for(int i=0;i<7;i++)if(abs(e->q[i]-e->goal[i])>10)return NO;
    return YES;
}
static BOOL left_accept(LeftEvidence *e,unsigned sent,const uint8_t *p,double t){
    if(!e->active || sent>=(unsigned)(3+motionBudget*4))return NO;
    if(!sent){
        if(!steadyEnough(e,t) || memcmp(p,mq,20))return NO;
        e->mask=0;e->started=t;
    }else{
        if(!motionBudget || !e->reply || p[0]!=(sent%8) || p[1] || p[2] || p[3] ||
           p[6] || p[7] || p[8]!=8 || p[9] || p[10] || p[11])return NO;
        unsigned id=p[4]+256u*p[5];
        if(sent<=2){
#ifdef NERO_SDK_PERCENT
            const uint8_t mode[8]={1,sent==1?255:1,NERO_SDK_PERCENT};
#else
            const uint8_t mode[8]={1,sent==1?255:1,1};
#endif
            if(e->pending || !steadyEnough(e,t) || id!=0x151 || memcmp(p+12,mode,8))return NO;
        }else{
            const int ids[4]={0x155,0x156,0x157,0x170};
            int part=(sent-3)%4;
            if(id!=(unsigned)ids[part] || (part==3 && motionValue(p+16)))return NO;
            if(!part){
                if(e->pending || !steadyEnough(e,t))return NO;
#ifndef NERO_SDK_PERCENT
                if(e->step && t-e->step<NERO_MIN_US/1e6)return NO;
#endif
                e->step=t;
            }
            if(t-e->step>.008)return NO;
#ifdef NERO_SDK_PERCENT
            for(int i=2*part;i<2*part+2 && i<7;i++){
                int v=motionValue(p+12+(i%2)*4),bound=destination[i],prev=e->q[i];
                if(bound<lo[i]*1000 || bound>hi[i]*1000 || v<lo[i]*1000 || v>hi[i]*1000 ||
                   abs(bound-prev)>160000)return NO;
#ifdef NERO_LEFT_TRIAL
                if(v<MIN(prev,bound) || v>MAX(prev,bound) || abs(v-prev)>30)return NO;
#else
                if(v!=bound)return NO;
#endif
                e->goal[i]=v;
            }
#else
            int batch=(sent-3)/4;
            int cap=MIN(NERO_STEP_CAP,5*(batch+1));
            for(int i=2*part;i<2*part+2 && i<7;i++){
                int v=motionValue(p+12+(i%2)*4),prev=batch?e->goal[i]:e->q[i];
                int bound=destination[i];
                if(bound<lo[i]*1000 || bound>hi[i]*1000 ||
                   v < MIN(bound,prev) || v > MAX(bound,prev) || abs(v-prev)>cap ||
                   abs(v-e->q[i])>cap+(batch?3:0) ||
                   abs(v-e->origin[i])>(motionBudget==3?30:160000)+10)return NO;
                e->goal[i]=v;
            }
#endif
            if(part==3)e->mask=0;
        }
    }
    if(e->pending>=4)return NO;
    if(!e->pending)e->queued=t;
    memcpy(e->echo[e->pending++],p,20);
    return YES;
}

static BOOL left_observe(LeftEvidence *e,unsigned sent,const uint8_t *p,double t){
    e->reason=20;
    if(e->pending && t-e->queued>.020)return NO;
    e->reason=21;
    if(e->pending && !memcmp(e->echo[0],p,20)){
        --e->pending;
        memmove(e->echo,e->echo+1,20*e->pending);
        return YES;
    }
    if(sent==1 && !e->reply && !memcmp(p,mr,20)){e->reply=YES;return YES;}
    if(memcmp(p,"\xff\xff\xff\xff",4) || p[6] || p[7] || p[8]!=8 || p[9] || p[10] || p[11])return NO;
    unsigned id=p[4]+256u*p[5];
    if(!((id>=0x251 && id<=0x257) || (id>=0x261 && id<=0x267) ||
         (id>=0x2a1 && id<=0x2a9)))return NO;
    if(!e->active)return YES;
    if(!e->started)e->started=t;
    int bit;
    if(id==0x2a1){
        e->reason=22;
        BOOL stateOK=p[13]==0;
#ifdef NERO_DIRECT_JOINT
        // Only arm_status 03. The control source, mode, trajectory and fault
        // bytes are still checked even when the arm reports a singularity.
        stateOK=stateOK || p[13]==3;
#endif
        if(p[12]!=1 || !stateOK || p[14]!=1 || p[15] || p[16]>(sent>=7) ||
           p[17] || p[18] || p[19])return NO;
        e->moving=p[16]!=0;bit=0;
    }else if(id>=0x261 && id<=0x267){
        e->reason=23;
        if(p[17]!=64 || !(p[12]|p[13]))return NO;
        bit=12+id-0x261;
    }else if(id>=0x251 && id<=0x257){
        e->reason=sent>=7?24:25;
        int speed=abs((int16_t)(p[12]*256+p[13]));
#ifdef NERO_LEFT_DELTA_OBSERVE
        // No control frame yet. A single isolated pulse invalidates ALL prior
        // standstill evidence. Until fresh proof, even the query is denied.
        if(sent<=1 && speed && e->pulse){e->reason=31;return NO;}
        if(sent<=1 && speed>20){
            if(speed>34){e->reason=32;return NO;}
            if(e->nonzero || t<e->quietAfter){e->reason=31;return NO;}
            e->pulse=YES;e->verifyBy=t+.650;
            e->newMask=0;e->verified=NO;e->zeroSince=0;
        }else if(sent<7 && speed>20)return NO;
#elif defined(NERO_SDK_PERCENT)
        if(sent<7 && speed>20)return NO;
#else
        if(speed > (sent>=7?34:20))return NO;
#endif
        unsigned axis=1u<<(id-0x251);
        if(speed){
            e->nonzero|=axis;
            if(sent<7)e->quietAfter=t+.180;
        }else e->nonzero&=~axis;
        bit=5+id-0x251;
    }else if((id>=0x2a5 && id<=0x2a7) || id==0x2a9){
        bit=id==0x2a9?4:1+id-0x2a5;
        e->reason=26;
        for(int i=2*(bit-1);i<2*bit && i<7;i++){
            int v=motionValue(p+12+(i%2)*4);
            if(v<lo[i]*1000 || v>hi[i]*1000)return NO;
            if(!e->received[bit])e->origin[i]=e->goal[i]=v;
#ifdef NERO_SDK_PERCENT
            if(sent<7){
                e->reason=29;
                if(abs(v-e->origin[i])>10)return NO;
            }else{
                e->reason=30;
                if(v<MIN(e->origin[i],e->goal[i])-50 || v>MAX(e->origin[i],e->goal[i])+50)return NO;
            }
            e->reason=26;
#else
            if(abs(v-e->goal[i])>(sent>=7?50:10))return NO;
#endif
            e->q[i]=v;
        }
    }else return YES;
    e->reason=27;
    if(e->received[bit] && t-e->received[bit]>(bit>=12?.040:.020))return NO;
    e->received[bit]=t;
    e->mask|=1u<<bit;
#ifdef NERO_LEFT_DELTA_OBSERVE
    if(e->pulse && sent<=1){
        // The pulse itself can never be part of a new zero-velocity group.
        if(!e->verified && t>e->verifyBy){e->reason=33;return NO;}
        if(!e->nonzero && !e->moving){
            e->newMask|=1u<<bit;
            if(e->newMask==0x7ffff){
                if(!e->zeroSince){
                    e->zeroSince=t;
                    memcpy(e->restMin,e->q,sizeof(e->q));
                    memcpy(e->restMax,e->q,sizeof(e->q));
                }
                for(int i=0;i<7;i++){
                    e->restMin[i]=MIN(e->restMin[i],e->q[i]);
                    e->restMax[i]=MAX(e->restMax[i],e->q[i]);
                    if(e->restMax[i]-e->restMin[i]>3){e->reason=34;return NO;}
                }
                if(t-e->zeroSince>=.500)e->verified=YES;
            }
        }
    }
#endif
    return YES;
}
