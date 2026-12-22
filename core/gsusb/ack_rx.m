// Separate manual experiment. Only the two registered NERO interfaces, no
// application transmit pipe. 05 still builds listen.m by itself, silent only.
#pragma push_macro("main")
#undef main
#define main unused_silent_entry
#include "listen.m"
#pragma pop_macro("main")
#include "operator_usb.h"

static void ack_rx(IOUSBHostInterface *u,IOUSBHostPipe *in,unsigned loc,unsigned rate,unsigned mps){
    uint32_t b[10]={0},cfg[3]={0},bt[5]={0};
    const uint32_t format[]={0xbeef},normal[]={1,0},stop[]={0,0};
    if(!in || mps!=32 || rate!=1000000 || stopping || read_info(u,5,cfg,12) || read_info(u,4,b,40))return;
    printf("USB sw=%u hw=%u flags=0x%x clock=%u\n",cfg[1],cfg[2],b[0],b[1]);
    if((cfg[0]>>24)!=0 || cfg[1]!=2 || cfg[2]!=1 || b[0]!=0xf3 || b[1]!=48000000 ||
       !timing(b,rate,bt) || bt[4]*(1+bt[0]+bt[1]+bt[2])!=48){puts("ERROR capabilities changed");return;}
    printf("TIMING prop=%u ph1=%u ph2=%u sjw=%u brp=%u\n",bt[0],bt[1],bt[2],bt[3],bt[4]);
    if(stopping || getppid()!=owner || !control(u,0,format,1) || stopping ||
       !control(u,1,bt,5) || stopping || getppid()!=owner || ferror(stdout))return;
    IOUSBDeviceRequest mode={.bmRequestType=0x41,.bRequest=2,.wValue=0,.wIndex=0,.wLength=8};
    NSMutableData *buf=[NSMutableData dataWithBytes:normal length:8];
    NSError *err=nil;NSUInteger n=0;
    @try{
        puts("START requested NORMAL_ACK_RX");
        if(![u sendDeviceRequest:mode data:buf bytesTransferred:&n completionTimeout:.5 error:&err] || n!=8){
            puts("ERROR START failed");failed=1;return;
        }
        ran++;receive(in,loc,mps);
    }@finally{
        if(control(u,2,stop,2))puts("STOP accepted");
        else{puts("ERROR STOP unconfirmed");failed=1;stopping=1;}
    }
}
static BOOL registered_arm(const char *serial,const char *loc){
    return (!strcmp(serial,"DEAD00000000000000000001") && !strcmp(loc,NERO_LEFT_TEXT)) ||
           (!strcmp(serial,"DEAD00000000000000000002") && !strcmp(loc,NERO_RIGHT_TEXT));
}
int main(int argc,char **argv){@autoreleasepool{
    if(argc==2 && !strcmp(argv[1],"--test")){
        const char *left="DEAD00000000000000000001", *right="DEAD00000000000000000002";
        const char *base="DEAD00000000000000000003";
        if(strtoul(NERO_LEFT_TEXT,NULL,16)!=NERO_LEFT_USB ||
           strtoul(NERO_RIGHT_TEXT,NULL,16)!=NERO_RIGHT_USB ||
           !registered_arm(left,NERO_LEFT_TEXT) || !registered_arm(right,NERO_RIGHT_TEXT) ||
           registered_arm(left,NERO_RIGHT_TEXT) || registered_arm(right,NERO_LEFT_TEXT) ||
           registered_arm(base,NERO_LEFT_TEXT) || registered_arm(base,NERO_RIGHT_TEXT) ||
           registered_arm(base,"71300000") || registered_arm(base,"72300000") ||
           registered_arm(left,"70100000") || registered_arm(right,"70200000"))return 1;
#ifdef NERO_USB_DOCK
        if(registered_arm(left,"71100000") || registered_arm(right,"71200000"))return 1;
#else
        if(registered_arm(left,"72100000") || registered_arm(right,"72200000"))return 1;
#endif
        return unused_silent_entry(argc,argv);
    }
    if(argc!=6 || strcmp(argv[1],"--ack-rx") || !getenv("NERO_MONITOR") ||
       strcmp(getenv("NERO_MONITOR"),"ACK_RX") || !registered_arm(argv[2],argv[3]) ||
       strcmp(argv[4],"1000000") || strcmp(argv[5],"4"))return 2;
    target=argv[2];expected_location=(uint32_t)strtoul(argv[3],NULL,16);
    bitrate=1000000;duration=4;owner=getppid();
    signal(SIGTERM,stop_now);signal(SIGINT,stop_now);signal(SIGHUP,stop_now);signal(SIGPIPE,SIG_IGN);
    setbuf(stdout,NULL);io_iterator_t it=0;io_service_t s;
    if(IOServiceGetMatchingServices(kIOMainPortDefault,IOServiceMatching("IOUSBHostInterface"),&it))return 1;
    while((s=IOIteratorNext(it))){inspect(s,ack_rx);IOObjectRelease(s);}
    IOObjectRelease(it);
    return failed || !ran || ferror(stdout);
}}
