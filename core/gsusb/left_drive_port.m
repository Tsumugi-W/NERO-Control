// Single-arm gs_usb transport. Original left profile or explicitly bound operator build.
// A local owner binds one bounded synchronous callback. Not a USB service.
#if defined(NERO_RIGHT_BENCH) && !defined(NERO_OPERATOR_V121)
#error Left adapter only
#endif
#if defined(NERO_OPERATOR_V121) && (!defined(NERO_LEFT_V121) || defined(STUDIO_NERO_QUERY) || defined(NERO_LEFT_VERIFY_ONLY))
#error Invalid operator build
#endif
#if defined(NERO_DRIVE_DISABLE) && (!defined(NERO_OPERATOR_V121) || defined(NERO_LEFT_MOTION))
#error Disable must be a dedicated operator build
#endif
#ifdef NERO_OPERATOR_V121
#include "operator_usb.h"
#ifdef NERO_RIGHT_BENCH
#define NERO_PORT_LOCATION NERO_RIGHT_USB
#define NERO_REPLY_BYTES 2,34,34,34,34,34,1,22
#else
#define NERO_PORT_LOCATION NERO_LEFT_USB
#define NERO_REPLY_BYTES 2,17,17,17,17,17,1,22
#endif
#else
#define NERO_PORT_LOCATION 0x71100000
#define NERO_REPLY_BYTES 2,17,17,17,17,17,1,22
#endif
#if defined(NERO_LEFT_MOTION) && !defined(NERO_LEFT_V121)
#error Motion requires the dedicated left V121 binding
#endif
#if defined(NERO_BOUNDED_MOVE)
#if !defined(NERO_OPERATOR_V121) || !defined(NERO_LEFT_MOTION) || defined(NERO_LEFT_TRIAL) || defined(NERO_METER_ONLY)
#error Separate movement profile required
#endif
#define BENCH_SECONDS 303.0
#elif defined(NERO_LEFT_MOTION)
#define BENCH_SECONDS 6.0
#else
#define BENCH_SECONDS 4.0
#endif
#include "../diagnostics/bench_transport.h"
#include <stdatomic.h>
#ifdef NERO_FIXTURE_TIME
#ifndef LEFT_DRIVE_FIXTURE
#error The synthetic clock must never be linked with an I/O transport
#endif
// In-memory fixtures only. A scheduled-out host process cannot advance the
// sample clock. Fault injection tests supply missing and late groups explicitly.
static double fakeTime=1.0;
__attribute__((visibility("default"))) double fixture_monotonic(void){return fakeTime;}
#define now() fixture_monotonic()
#define FIXTURE_TICK(micros) (fakeTime+=(micros)/1000000.0)
#else
#define FIXTURE_TICK(micros) usleep(micros)
#endif
#if defined(NERO_OPERATOR_DIAGNOSTIC)
#include "mac_diagnostic_guard.h"
#elif defined(NERO_LEFT_MOTION)
#include "left_motion_guard.h"
#elif defined(NERO_LEFT_V121)
#include "left_v121_guard.h"
#endif

typedef int (*Exchange)(void *, unsigned char *, double *, double);
typedef int (*Visit)(Exchange, Exchange, void *);
typedef struct {
    void *input, *output;
    double deadline;
    unsigned submitted;
    BOOL fault;
#ifdef NERO_LEFT_V121
    LeftEvidence proof;
#endif
} Window;

static int transfer(Window *w, uint8_t *buf, double *stamp, double deadline, BOOL tx) {
    (void)eligible; // The readback-only gate in bench_transport.h is not the drive gate.
    double t=now();
    if(!w || !buf || !stamp || w->fault || !isfinite(deadline) || stopping ||
       owner!=getppid() || deadline<=t || w->deadline<=t)return -1;
    w->fault=YES; // even a partial transfer consumes the request
    if(tx){
#ifdef NERO_LEFT_V121
        if(!left_accept(&w->proof, w->submitted, buf, t))return -1;
#else
        uint8_t expected[20]={0,0,0,0, 0x71,4,0,0, 8,0,0,0, 8,1,0,0,0,0,0,0};
        if(w->submitted>=2)return -1;
        expected[0]=w->submitted;
        expected[13]=w->submitted+1;
        if(memcmp(expected,buf,20))return -1;
#endif
        w->submitted++;
    }
    @autoreleasepool{
        IOUSBHostPipe *pipe=(__bridge IOUSBHostPipe *)(tx?w->output:w->input);
        NSMutableData *block=tx?[NSMutableData dataWithBytes:buf length:20]:
                                 [NSMutableData dataWithLength:32];
        NSError *err=nil;
        NSUInteger n=0;
        double timeout=fmin(.10, fmin(deadline,w->deadline)-now());
        if(!pipe || timeout<.001 || ![pipe sendIORequestWithData:block bytesTransferred:&n
               completionTimeout:timeout error:&err] || n!=20)return -1;
        *stamp=now();
        if(*stamp>deadline || *stamp>w->deadline || stopping || owner!=getppid())return -1;
        if(!tx)memcpy(buf,block.bytes,20);
#ifdef NERO_LEFT_V121
        if(!tx && !left_observe(&w->proof,w->submitted,buf,*stamp)){
#ifdef NERO_LEFT_MOTION
            return -(int)w->proof.reason;
#else
            return -28;
#endif
        }
#endif
        w->fault=NO;
        return 20;
    }
}
static int rx(void *w,uint8_t *b,double *ts,double end){return transfer(w,b,ts,end,NO);}
static int tx(void *w,uint8_t *b,double *ts,double end){return transfer(w,b,ts,end,YES);}

#ifndef LEFT_DRIVE_FIXTURE
static Visit callback;
static atomic_flag occupied=ATOMIC_FLAG_INIT;
static void receive_window(IOUSBHostInterface *dev, IOUSBHostPipe *in,double deadline){
    NSError *error=nil;
    __attribute__((objc_precise_lifetime)) IOUSBHostPipe *out=[dev copyPipeWithAddress:0x02 error:&error];
    __attribute__((objc_precise_lifetime)) IOUSBHostPipe *input=in;
    if(!out || !callback){failed=1;return;}
    Window w={.input=(__bridge void *)input,.output=(__bridge void *)out,.deadline=deadline};
    // Drain startup backlog, never use it to authorize a write.
    double until=now()+.5, stamp=0;
    uint8_t scratch[20];
    while(now()<until){
        if(rx(&w,scratch,&stamp,deadline)!=20){failed=1;return;}
    }
#ifdef NERO_LEFT_V121
    w.proof=(LeftEvidence){.active=YES};
#endif
    if(callback(rx,tx,&w)!=0 || w.fault || now()>deadline)failed=1;
}

// Linked only into a separately commissioned local operator session. The
// App and MCP never load this library. The inherited bench_interface checks
// the selected S/N, location, capabilities, 1 Mbit/s and endpoints before callback.
__attribute__((visibility("default")))
#ifdef NERO_OPERATOR_V121
int NERO_ONE_VISIT(Visit visit){@autoreleasepool{
#elif defined(NERO_LEFT_MOTION) && defined(NERO_LEFT_TRIAL)
int nero_left_trial_visit(Visit visit){@autoreleasepool{
#elif defined(NERO_LEFT_MOTION)
int nero_left_meter_visit(Visit visit){@autoreleasepool{
#elif defined(NERO_LEFT_V121)
int nero_left_v121_visit(Visit visit){@autoreleasepool{
#else
int nero_left_visit(Visit visit){@autoreleasepool{
#endif
    if(!visit || atomic_flag_test_and_set(&occupied))return -1;
    callback=visit; owner=getppid(); failed=0; ran=seen=0; stopping=0;
    @try{
        io_iterator_t it=0;
        if(IOServiceGetMatchingServices(kIOMainPortDefault,IOServiceMatching("IOUSBHostInterface"),&it))
            return -1;
        io_service_t s;
        while((s=IOIteratorNext(it))){bench_interface(s);IOObjectRelease(s);}
        IOObjectRelease(it);
        return failed || ran!=1 || seen!=1 ? -1:0;
    }@finally{
        callback=NULL;
        atomic_flag_clear(&occupied);
    }
}}
#else
// Unit fixture: no exported function enumerates or opens USB.
static void receive_window(IOUSBHostInterface *dev, IOUSBHostPipe *in,double deadline){
    (void)dev;(void)in;(void)deadline;abort();
}
#ifdef NERO_LEFT_MOTION
#include "left_motion_fixture.h"
#else
#ifdef NERO_DRIVE_DISABLE
#define MemoryPipe NeroDisableFixturePipe
#elif defined(NERO_LEFT_VERIFY_ONLY)
#define MemoryPipe NeroLeftVerifyFixturePipe
#elif defined(NERO_LEFT_V121)
#define MemoryPipe NeroLeftSdkFixturePipe
#endif
@interface MemoryPipe : NSObject
@property(nonatomic,strong) NSMutableArray<NSData *> *fifo;
@property(nonatomic) BOOL enabled;
@end
@implementation MemoryPipe
- (BOOL)sendIORequestWithData:(NSMutableData *)data bytesTransferred:(NSUInteger *)n
           completionTimeout:(double)timeout error:(NSError **)err {
    (void)timeout;(void)err;
    if(data.length==20){
        const uint8_t *bytes=data.bytes;
        if(bytes[4]==0x71)self.enabled=bytes[13]==2;
        [self.fifo addObject:[data copy]];
#ifdef NERO_LEFT_V121
        if(bytes[4]==0xaf){
            [self.fifo addObject:[NSData dataWithBytes:leftVersionReply length:20]];
        }
#endif
    }else{
        if(!self.fifo.count){
#ifdef NERO_LEFT_V121
            FIXTURE_TICK(5000);
#endif
            unsigned ids[]={0x2a1,0x2a5,0x2a6,0x2a7,0x2a9,0x261,0x262,0x263,0x264,0x265,0x266,0x267
#ifdef NERO_LEFT_V121
                ,0x251,0x252,0x253,0x254,0x255,0x256,0x257
#endif
            };
            for(unsigned i=0;i<sizeof(ids)/sizeof(ids[0]);i++){
                uint8_t p[20]={255,255,255,255,ids[i]&255,ids[i]>>8,0,0,8};
                if(i==0)p[12]=1;
                if(i>=5 && i<12 && self.enabled)p[17]=64;
#ifdef NERO_LEFT_V121
                if(!i){p[13]=self.enabled?0:6;p[14]=1;}
                if(i>=5 && i<12)p[13]=239;
                if(i==1)p[15]=1; // 0.001 degree, nonempty joint sample
#endif
                [self.fifo addObject:[NSData dataWithBytes:p length:20]];
            }
        }
        memcpy(data.mutableBytes,self.fifo.firstObject.bytes,20);
        [self.fifo removeObjectAtIndex:0];
    }
    *n=20;return YES;
}
@end
__attribute__((visibility("default")))
int nero_fixture_visit(Visit visit){@autoreleasepool{
    (void)bench_interface;
    owner=getppid();
    __attribute__((objc_precise_lifetime)) MemoryPipe *pipe=[MemoryPipe new];pipe.fifo=[NSMutableArray array];
#ifdef NERO_DRIVE_DISABLE
    pipe.enabled=YES;
#endif
    Window w={.input=(__bridge void *)pipe,.output=(__bridge void *)pipe,.deadline=now()+4.};
#ifdef NERO_LEFT_V121
    w.proof.active=YES;
#endif
    int rc=visit(rx,tx,&w);
#ifdef NERO_OPERATOR_DIAGNOSTIC
#ifdef NERO_FW_ONLY
    return (rc || w.fault || w.submitted!=1 || !w.proof.echo || !w.proof.reply)?-1:0;
#else
    return (rc || w.fault || w.submitted!=0)?-1:0;
#endif
#elif defined(NERO_DRIVE_DISABLE)
    return (rc || w.fault || w.submitted!=2 || pipe.enabled)?-1:0;
#elif defined(NERO_LEFT_VERIFY_ONLY)
    return (rc || w.fault || w.submitted!=1 || pipe.enabled)?-1:0;
#else
    return (rc || w.fault || w.submitted!=2 || !pipe.enabled)?-1:0;
#endif
}}
#endif
#endif
