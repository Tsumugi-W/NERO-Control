// One bound arm per build. The default is left enable. Disable requires
// a different binary and an independent load support procedure.
#if !defined(NERO_LEFT_V121) || (defined(NERO_RIGHT_BENCH) && !defined(NERO_OPERATOR_V121)) || defined(STUDIO_NERO_QUERY)
#error Incompatible left-arm session
#endif
_Static_assert(BENCH_LOCATION==NERO_PORT_LOCATION && RATE==1000000, "wrong binding");

typedef struct {
    BOOL active, echo, reply;
    uint32_t seen, cycles;
    double first, last, start;
} LeftEvidence;

static const uint8_t leftVersionQuery[20]={0,0,0,0,0xaf,4,0,0,1,0,0,0,1};
// Match the full per-arm response. Public profiles are synthetic.
// This is an additional consistency check, not a factory device identifier.
static const uint8_t leftVersionReply[20]={
    255,255,255,255,0xaf,4,0,0,8,0,0,0,NERO_REPLY_BYTES};

static BOOL left_accept(LeftEvidence *e,unsigned sent,const uint8_t *p,double t){
    if(!e->active || e->cycles<3 || t-e->last>.04 || t-e->start<.10)return NO;
    if(!sent && !memcmp(p,leftVersionQuery,20)){
        *e=(LeftEvidence){.active=YES};
        return YES;
    }
#ifndef NERO_LEFT_VERIFY_ONLY
#ifdef NERO_DRIVE_DISABLE
    static const uint8_t action[20]={1,0,0,0,0x71,4,0,0,8,0,0,0,8,1};
#else
    static const uint8_t action[20]={1,0,0,0,0x71,4,0,0,8,0,0,0,8,2};
#endif
    if(sent==1 && e->echo && e->reply && !memcmp(p,action,20))return YES;
#endif
    return NO;
}

static BOOL left_observe(LeftEvidence *e,unsigned sent,const uint8_t *p,double t){
    if(sent==2)return YES; // Python continues monitoring. No further writes are possible.
    if(sent==1 && !e->echo && !memcmp(p,leftVersionQuery,20)){e->echo=YES;return YES;}
    if(sent==1 && !e->reply && !memcmp(p,leftVersionReply,20)){e->reply=YES;return YES;}
    if(memcmp(p,"\xff\xff\xff\xff",4) || p[6] || p[7] || p[8]!=8 || p[9] || p[10] || p[11])return NO;
    unsigned id=p[4]+256u*p[5];
    if(!((id>=0x251 && id<=0x257) || (id>=0x261 && id<=0x267) ||
         (id>=0x2a1 && id<=0x2a9)))return NO;
    if(!e->active)return YES; // purge initial buffered telemetry
    unsigned bit=0;
    if(id==0x2a1){
#ifdef NERO_DRIVE_DISABLE
        static const uint8_t baseline[]={1,0,1,0,0,0,0,0};
#else
        static const uint8_t baseline[]={1,6,1,0,0,0,0,0};
#endif
        if(memcmp(p+12,baseline,8))return NO;
        bit=1;
    }else if(id>=0x261 && id<=0x267){
#ifdef NERO_DRIVE_DISABLE
        if(p[17]!=64)return NO;
#else
        if(p[17])return NO;
#endif
        bit=1u<<(1+id-0x261);
    }else if(id>=0x251 && id<=0x257){
#ifndef NERO_DRIVE_DISABLE
        if(p[12] || p[13])return NO;
#endif
        bit=1u<<(8+id-0x251);
    }else if(id>=0x2a5 && id<=0x2a7)bit=1u<<(15+id-0x2a5);
    else if(id==0x2a9)bit=1u<<18;
    if(sent && !(e->echo && e->reply))return YES;
    if(!e->seen)e->first=t;
    if(t-e->first>.04)return NO;
    if(!e->start)e->start=t;
    e->seen|=bit;
    if(e->seen==0x7ffff){e->cycles++;e->last=t;e->seen=0;}
    return YES;
}
