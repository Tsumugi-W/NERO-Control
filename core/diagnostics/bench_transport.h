// Dedicated, bounded bench check. No arbitrary CAN write, mode selection, SDK
// or API entry point. Reuse 05's USB property, clock, timing and STOP helpers.
#pragma push_macro("main")
#undef main
#define main unused_silent_main
#include "../gsusb/listen.m"
#pragma pop_macro("main")
#include <assert.h>

#ifdef NERO_RIGHT_BENCH
static const char *benchSN="DEAD00000000000000000002";
#if defined(NERO_OPERATOR_V121) && defined(NERO_USB_DOCK)
enum { BENCH_LOCATION=0x72200000, RATE=1000000 };
#elif (defined(STUDIO_NERO_QUERY) && defined(STUDIO_HUB_2)) || defined(NERO_OPERATOR_V121)
enum { BENCH_LOCATION=0x71200000, RATE=1000000 };
#else
enum { BENCH_LOCATION=0x70200000, RATE=1000000 };
#endif
#else
static const char *benchSN="DEAD00000000000000000001";
#if defined(NERO_OPERATOR_V121) && defined(NERO_USB_DOCK)
enum { BENCH_LOCATION=0x72100000, RATE=1000000 };
#elif defined(NERO_LEFT_V121) || (defined(STUDIO_NERO_QUERY) && defined(STUDIO_HUB_2))
enum { BENCH_LOCATION=0x71100000, RATE=1000000 };
#else
enum { BENCH_LOCATION=0x70100000, RATE=1000000 };
#endif
#endif
typedef struct {
    double last[5], first, completed;
    unsigned mask, sets;
    BOOL reject, submitted, echo;
} Evidence;

// Only fresh, repeated 7-axis NERO groups plus status, never a single ID.
static BOOL eligible(Evidence *e, const uint8_t *p, double t, double start) {
    if(e->submitted)return NO;
    unsigned ident=p[4]+256u*p[5];
    if (p[8]!=8 || (ident>=0x150 && ident<=0x18f) ||
        (ident>=0x470 && ident<=0x47f) || (ident>=0x4a0 && ident<=0x4cf))
        e->reject=YES;
    if(e->reject)return NO;
    const unsigned ids[5]={0x2a1,0x2a5,0x2a6,0x2a7,0x2a9};
    for(unsigned i=0;i<5;i++)if(ident==ids[i]){
        if(i)for(unsigned j=12;j<(i==4?16:20);j+=4){
            uint32_t v;memcpy(&v,p+j,4);
            int32_t mdeg=(int32_t)ntohl(v);
            if(mdeg < -360000 || mdeg > 360000){e->reject=YES;return NO;}
        }
        e->last[i]=t;e->mask|=1u<<i;
    }
    if(e->mask!=31)return NO;
    for(unsigned i=0;i<5;i++)if(t-e->last[i]>.04)return NO;
    e->mask=0;
    if(!e->sets)e->first=t;
    e->sets++;e->completed=t;
    return e->sets>=3 && t-e->first>=.05 && t-start>=.50 && t-start<3.;
}

static void receive_window(IOUSBHostInterface *, IOUSBHostPipe *,double);

// The operator CLI reports a Chinese summary. Other tools keep the native trace.
#ifdef NERO_CONCISE_TERMINAL
#define BENCH_NOTE(...) ((void)0)
#else
#define BENCH_NOTE(...) printf(__VA_ARGS__)
#endif

static void check_adapter(IOUSBHostInterface *dev, IOUSBHostPipe *in){
    uint32_t b[10]={0},cfg[3]={0},bt[5]={0};
    const uint32_t format[]={0xbeef},stop[]={0,0};
    if(!in || stopping || read_info(dev,5,cfg,12) || read_info(dev,4,b,40))return;
    BENCH_NOTE("USB sw=%u hw=%u flags=%x clock=%u\n",cfg[1],cfg[2],b[0],b[1]);
    if((cfg[0]>>24)!=0 || cfg[1]!=2 || cfg[2]!=1 || b[0]!=0xf3 || b[1]!=48000000 ||
       !timing(b,RATE,bt) || bt[4]*(1+bt[0]+bt[1]+bt[2])!=48)return;
    BENCH_NOTE("TIMING %u %u %u %u %u\n",bt[0],bt[1],bt[2],bt[3],bt[4]);
    if(stopping || getppid()!=owner || !control(dev,0,format,1) || stopping ||
       !control(dev,1,bt,5) || stopping || getppid()!=owner || ferror(stdout))return;
    // This experiment is explicitly normal from the outset. No fallback.
    const uint32_t normal[]={1,0};
    IOUSBDeviceRequest mode={.bmRequestType=0x41,.bRequest=2,.wValue=0,.wIndex=0,.wLength=8};
    NSMutableData *buf=[NSMutableData dataWithBytes:normal length:8];
    NSError *err=nil;NSUInteger n=0;
    @try{
        double t=now();
        BENCH_NOTE("START requested NORMAL_ACK %.9f\n",t);
        if(![dev sendDeviceRequest:mode data:buf bytesTransferred:&n completionTimeout:.5 error:&err] || n!=8){
            puts("ERROR START failed");failed=1;return;
        }
        ran++;receive_window(dev,in,t+BENCH_SECONDS);
    }@finally{
        if(control(dev,2,stop,2))BENCH_NOTE("STOP accepted\n");
        else{puts("ERROR STOP unconfirmed");failed=1;}
        BENCH_NOTE("CLOSED %.9f\n",now());
    }
}

static void bench_interface(io_service_t s){
    if(stopping || seen || prop(s,CFSTR("idVendor"))!=0x1d50 || prop(s,CFSTR("idProduct"))!=0x606f ||
       prop(s,CFSTR("locationID"))!=BENCH_LOCATION || prop(s,CFSTR("bInterfaceClass"))!=255 ||
       prop(s,CFSTR("bInterfaceNumber"))!=0)return;
    CFTypeRef sn=IORegistryEntryCreateCFProperty(s,CFSTR("USB Serial Number"),kCFAllocatorDefault,0);
    char serial[128]={0};
    if(sn && CFGetTypeID(sn)==CFStringGetTypeID())CFStringGetCString(sn,serial,sizeof(serial),kCFStringEncodingUTF8);
    if(sn)CFRelease(sn);
    if(strcmp(serial,benchSN))return;
    seen++;
    BENCH_NOTE("USB %08x SN=%s\n",BENCH_LOCATION,serial);
    NSError *err=nil;
    IOUSBHostInterface *dev=[[IOUSBHostInterface alloc] initWithIOService:s options:IOUSBHostObjectInitOptionsNone queue:nil error:&err interestHandler:nil];
    if(!dev){printf("ERROR open 0x%08x\n",(unsigned)err.code);return;}
    @try{
        if(!dev.configurationDescriptor || !dev.interfaceDescriptor || dev.interfaceDescriptor->bInterfaceNumber)return;
        const uint8_t *d=(const uint8_t *)dev.configurationDescriptor;
        unsigned len=dev.configurationDescriptor->wTotalLength,rx=0,tx=0;BOOL active=NO;
        if(len<9 || len>4096)return;
        for(unsigned off=0;off+2<=len;){
            unsigned size=d[off],type=d[off+1];
            if(size<2 || off+size>len)return;
            if(type==4)active=(size>=9 && !d[off+2] && !d[off+3] && d[off+5]==255);
            if(active && type==5 && size>=7 && (d[off+3]&3)==2 && d[off+4]==32 && !d[off+5]){
                rx+=d[off+2]==0x81;tx+=d[off+2]==0x02;
            }
            off+=size;
        }
        if(rx!=1 || tx!=1){puts("ERROR endpoints");return;}
        check_adapter(dev,[dev copyPipeWithAddress:0x81 error:&err]);
    }@finally{[dev destroy];}
}
