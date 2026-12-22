// Two separate builds. No drive, mode, parameter or position frames.
#if !defined(NERO_OPERATOR_V121) || defined(NERO_LEFT_MOTION) || defined(NERO_DRIVE_DISABLE)
#error Diagnostic and command transports must not be combined
#endif
_Static_assert(BENCH_LOCATION==NERO_PORT_LOCATION && RATE==1000000,"wrong binding");
typedef struct {
    BOOL active,echo,reply;
    double started,seen[19];
} LeftEvidence;

static const uint8_t leftVersionReply[20]={
    255,255,255,255,0xaf,4,0,0,8,0,0,0,NERO_REPLY_BYTES};
#ifdef NERO_FW_ONLY
static const uint8_t query[20]={0,0,0,0,0xaf,4,0,0,1,0,0,0,1};
#endif
static BOOL left_accept(LeftEvidence *e,unsigned sent,const uint8_t *p,double t){
#ifdef NERO_FW_ONLY
    if(!e->active || !e->started || sent || t-e->started<.10 || memcmp(p,query,20))return NO;
    for(int i=0;i<19;i++)if(!e->seen[i] || t<e->seen[i] || t-e->seen[i]>.040)return NO;
    return YES;
#else
    (void)e;(void)sent;(void)p;(void)t;
    return NO;
#endif
}

static BOOL left_observe(LeftEvidence *e,unsigned sent,const uint8_t *p,double t){
#ifdef NERO_FW_ONLY
    if(sent==1 && !e->echo && !memcmp(p,query,20)){e->echo=YES;return YES;}
    if(sent==1 && !e->reply && !memcmp(p,leftVersionReply,20)){e->reply=YES;return YES;}
#else
    (void)sent;(void)leftVersionReply;
#endif
    if(memcmp(p,"\xff\xff\xff\xff",4) || p[6] || p[7] || p[8]!=8 || p[9] || p[10] || p[11])return NO;
    unsigned id=p[4]+256u*p[5];
    int i;
    if(id==0x2a1)i=0;
    else if(id>=0x2a5 && id<=0x2a7)i=id-0x2a5+1;
    else if(id==0x2a9)i=4;
    else if(id>=0x251 && id<=0x257)i=id-0x251+5;
    else if(id>=0x261 && id<=0x267)i=id-0x261+12;
    else return (id>=0x2a2 && id<=0x2a4) || id==0x2a8;
    if(e->active){
        if(!e->started)e->started=t;
        e->seen[i]=t;
    }
    return YES;
}
