#import <Foundation/Foundation.h>
#include <signal.h>
#include <math.h>
static volatile sig_atomic_t stopping=0;
#import <IOUSBHost/IOUSBHost.h>
#import <IOKit/IOKitLib.h>
#import <IOUSBHost/AppleUSBDescriptorParsing.h>
static int read_info(IOUSBHostInterface *dev, uint8_t req, uint32_t *buf, uint16_t len){
  if(!((req==5 && len==12)||(req==4 && len==40)||(req==14 && len==12))) return -1;
  IOUSBDeviceRequest r={.bmRequestType=0xc1,.bRequest=req,.wValue=(req==5?1:0),.wIndex=0,.wLength=len};
  NSMutableData *b=[NSMutableData dataWithLength:len];
  NSUInteger n=0;NSError *err=nil;
  if(![dev sendDeviceRequest:r data:b bytesTransferred:&n completionTimeout:1 error:&err] || n!=len){
    printf("USB IN %u failed (%lu) %s\n",req,(unsigned long)n,err.description.UTF8String);return -1;
  }
  memcpy(buf,b.bytes,len);return 0;
}
// Host arrival times share the Python 3.13 monotonic epoch (mach_absolute_time).
#include <unistd.h>
static double now(void){return clock_gettime_nsec_np(CLOCK_UPTIME_RAW)/1e9;}
static unsigned duration, failed;
static pid_t owner;
static const char *target;
static uint32_t expected_location, bitrate;

static void receive(IOUSBHostPipe *pipe, unsigned loc, unsigned mps){
  unsigned packets=0,timeouts=0;
  double start=now();
  printf("BEGIN %.9f %08x %u\n",start,loc,bitrate);
  NSMutableData *block=[NSMutableData dataWithLength:mps];
  while(!stopping && now()-start<duration && getppid()==owner && !ferror(stdout)){
    @autoreleasepool{
      NSError *err=nil;NSUInteger n=0;
      double left=duration-(now()-start);
      if(left<=.01)break;
      if(![pipe sendIORequestWithData:block bytesTransferred:&n completionTimeout:fmin(.2,left-.005) error:&err]){
        if(err && !n && (err.code==kIOReturnTimeout || (uint32_t)err.code==0xe0004051)){
          timeouts++;
          printf("TIMEOUT %.9f 0x%08x\n",now(),(unsigned)err.code);
          continue;
        }
        printf("ERROR USB IN n=%lu %s\n",(unsigned long)n,err?err.description.UTF8String:"unknown");
        failed=1;break;
      }
      if(!n || n>mps){puts("ERROR unexpected USB length");failed=1;break;}
      // Preserve every transfer, including error/echo/overflow packets, in a single line.
      const uint8_t *pkt=block.bytes;
      static const char h[]="0123456789abcdef";
      char hex[129];
      for(unsigned j=0;j<n;j++){hex[2*j]=h[pkt[j]>>4];hex[2*j+1]=h[pkt[j]&15];}
      hex[n*2]=0;
      printf("RX %.9f %s\n",now(),hex);
      packets++;
    }
  }
  printf("END %.9f packets=%u timeouts=%u\n",now(),packets,timeouts);
}
static uint32_t prop(io_service_t s,CFStringRef key){
    CFTypeRef v=IORegistryEntryCreateCFProperty(s,key,kCFAllocatorDefault,0);
    int32_t out=-1;
    if(v && CFGetTypeID(v)==CFNumberGetTypeID())CFNumberGetValue(v,kCFNumberSInt32Type,&out);
    if(v)CFRelease(v);
    return (uint32_t)out;
}
// Exact USB management requests to a gs_usb adapter. Only START with LISTEN_ONLY is allowed.
// No CAN transmission endpoint is obtained by this program.

static void stop_now(int sig){(void)sig;stopping=1;}
static unsigned ran=0, seen=0;
static BOOL control(IOUSBHostInterface *u,unsigned req,const uint32_t *v,size_t words){
    BOOL safe=(req==0 && words==1 && v[0]==0xbeef) ||
      (req==1 && words==5 && v[0] && v[1] && v[2] && v[3]==1 && v[4]) ||
      (req==2 && words==2 && ((v[0]==1 && v[1]==1)||(v[0]==0 && v[1]==0)));
    if(!safe)return NO;
    NSUInteger n=0; NSError *err=nil;
    NSMutableData *b=[NSMutableData dataWithBytes:v length:4*words];
    IOUSBDeviceRequest q={.bmRequestType=0x41,.bRequest=req,.wValue=(req==0),.wIndex=0,.wLength=4*words};
    BOOL ok=[u sendDeviceRequest:q data:b bytesTransferred:&n completionTimeout:1 error:&err];
    if(!ok || n!=4*words){printf("USB 配置请求 %u 失败 transferred=%lu %s\n",req,(unsigned long)n,err ? err.description.UTF8String : "short transfer");return NO;}
    return YES;
}
static int timing(const uint32_t *b,unsigned rate,uint32_t *out){
    if(!b[1] || b[1]>500000000 || b[2]>b[3] || b[4]>b[5] || b[3]>512 || b[5]>256 ||
       b[6]<1 || !b[7] || b[7]>b[8] || b[8]>65536 || b[9]<1 || b[9]>65536 ||
       (rate!=1000000 && rate!=500000 && rate!=250000 && rate!=125000))return 0;
    double best=1.0;int found=0;
    for(unsigned brp=b[7];brp<=b[8];brp+=b[9]){
        uint64_t div=(uint64_t)brp*rate;
        if(div>b[1] || b[1]%div)continue;
        unsigned tq=b[1]/div;
        if(tq<8 || tq>512)continue;
        for(unsigned s2=b[4];s2<=b[5] && s2+2<tq;s2++){
            unsigned s1=tq-1-s2;if(s1<2||s1<b[2]||s1>b[3]||!s2)continue;
            double sp=1.-(double)s2/tq;
            double loss=fabs(sp-(rate==1000000?0.75:0.875));
            if(loss<best && loss<0.05){
                out[0]=s1/2;out[1]=s1-out[0];out[2]=s2;out[3]=1;out[4]=brp;
                best=loss;found=1;
            }
        }
    }
    return found;
}
static void listen_only(IOUSBHostInterface *u,IOUSBHostPipe *pipe,unsigned loc,unsigned rate,unsigned mps){
    uint32_t b[10]={0},cfg[3]={0},st[3]={0},bt[5]={0};
    const uint32_t format[]={0xbeef},start[]={1,1},stop[]={0,0};
    if(!pipe || (mps!=32 && mps!=64) || stopping){puts("未取得 USB IN 端点或请求退出，跳过");return;}
    if(read_info(u,5,cfg,12) || (cfg[0]>>24)!=0 || read_info(u,4,b,40)){
        puts("设备能力未知或通道数不匹配，跳过");return;}
    printf("USB firmware=%u flags=0x%x LISTEN_ONLY=%u clock=%u\n",cfg[1],b[0],b[0]&1,b[1]);
    if(!(b[0]&1) || !timing(b,rate,bt)){puts("缺少静默能力或不支持该位率，跳过");return;}
    if(b[0]&8192u){
        if(read_info(u,14,st,12) || st[0]!=4){puts("设备未报告已停止，避免干扰，跳过");return;}
    }
    printf("TIMING prop=%u ph1=%u ph2=%u sjw=%u brp=%u\n",bt[0],bt[1],bt[2],bt[3],bt[4]);
    if(getppid()!=owner || stopping || !control(u,0,format,1) || stopping || !control(u,1,bt,5) || stopping || getppid()!=owner)return;
    @try{
        puts("START requested LISTEN_ONLY");
        if(!control(u,2,start,2)){puts("静默启动失败，禁止回退");return;}
        printf("LISTEN_ONLY 请求已接受 %08x %u bit/s\n",loc,rate);
        ran++; receive(pipe,loc,mps);
    } @finally{
        if(control(u,2,stop,2))puts("STOP accepted");
        else {puts("无法确认适配器监听已结束。停止后续检查，请现场核查。");failed=1;stopping=1;}
    }
}

typedef void (*ReceiveOnly)(IOUSBHostInterface *,IOUSBHostPipe *,unsigned,unsigned,unsigned);
static void inspect(io_service_t s,ReceiveOnly rx){
    if(prop(s,CFSTR("idVendor"))!=0x1d50 ||prop(s,CFSTR("idProduct"))!=0x606f ||
       prop(s,CFSTR("bInterfaceNumber"))!=0 ||prop(s,CFSTR("bInterfaceClass"))!=255)return;
    uint32_t loc=prop(s,CFSTR("locationID"));char serial[128]={0};
    CFTypeRef sn=IORegistryEntryCreateCFProperty(s,CFSTR("USB Serial Number"),kCFAllocatorDefault,0);
    if(sn && CFGetTypeID(sn)==CFStringGetTypeID())CFStringGetCString(sn,serial,sizeof(serial),kCFStringEncodingUTF8);
    if(sn)CFRelease(sn);
    if(stopping || seen || strcmp(serial,target) || loc!=expected_location)return;
    seen++;
    printf("USB %08x SN=%s 目标位率=%u\n",loc,serial,bitrate);
  NSError *err=nil;
  IOUSBHostInterface *u=[[IOUSBHostInterface alloc] initWithIOService:s options:IOUSBHostObjectInitOptionsNone queue:nil error:&err interestHandler:nil];
  if(!u){printf("USB 接口打开失败，未采样。 %s\n",err.description.UTF8String);return;}
  @try {
    if(!u.configurationDescriptor||!u.interfaceDescriptor||u.interfaceDescriptor->bInterfaceNumber!=0)return;
    IOUSBHostPipe *pipe=nil;unsigned packet_size=0;
    const uint8_t *desc=(const uint8_t *)u.configurationDescriptor;
    unsigned limit=u.configurationDescriptor->wTotalLength;
    int active=0;
    if(limit<9 || limit>4096){puts("配置描述符长度异常");return;}
    for(unsigned off=0;off+2<=limit;){
        unsigned n=desc[off],type=desc[off+1];
        if(n<2 || off+n>limit)break;
        if(type==4 && n>=9)active=(desc[off+2]==0 && desc[off+3]==0 && desc[off+5]==255);
        if(active && type==5 && n>=7){
            unsigned addr=desc[off+2],kind=desc[off+3]&3,mps=desc[off+4]+256*desc[off+5];
            printf("USB ep=0x%02x type=%u maxPacket=%u\n",addr,kind,mps);
            if(addr==0x81 && kind==2 && (mps==32||mps==64) && !pipe){
               packet_size=mps;
               pipe=[u copyPipeWithAddress:addr error:&err];
               if(pipe)printf("已获取 Bulk IN 0x%02x\n",addr);
               else printf("Bulk IN 打开失败 %s\n",err?err.description.UTF8String:"unknown");
            }
        }
        off+=n;
    }
    rx(u,pipe,loc,bitrate,packet_size);
  }@finally{[u destroy];}
}
int main(int argc, char **argv){@autoreleasepool{
    if(argc==2 && strcmp(argv[1],"--test")==0){
        uint32_t v[]={1,48000000,1,16,1,8,4,1,1024,1},out[5];
        for(unsigned x=125000;x<=1000000;x*=2){
            if(!timing(v,x,out) || x*out[4]*(1+out[0]+out[1]+out[2])!=v[1])return 4;
        }
        if(timing(v,123456,out))return 5;
        v[9]=0;if(timing(v,1000000,out))return 6;
        puts("离线位率计算通过。未打开 USB。");return 0;
    }
    if(argc!=6 || strcmp(argv[1],"--listen-only") || !getenv("NERO_MONITOR")
       || strcmp(getenv("NERO_MONITOR"),"LISTEN"))return 2;
    target=argv[2];
    if(strlen(target)!=24 || strspn(target,"0123456789ABCDEF")!=24 ||
       strlen(argv[3])!=8 || strspn(argv[3],"0123456789abcdef")!=8)return 2;
    expected_location=(uint32_t)strtoul(argv[3],NULL,16);
    if(strcmp(argv[4],"1000000") && strcmp(argv[4],"500000") &&
       strcmp(argv[4],"250000") && strcmp(argv[4],"125000"))return 2;
    bitrate=atoi(argv[4]);
    if(strcmp(argv[5],"4") && strcmp(argv[5],"60"))return 2;
    duration=atoi(argv[5]); owner=getppid();
    signal(SIGINT,stop_now);signal(SIGTERM,stop_now);signal(SIGHUP,stop_now);signal(SIGPIPE,SIG_IGN);

    setbuf(stdout,NULL);io_iterator_t it=0;io_service_t s;
    if(IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOUSBHostInterface"), &it))return 1;
    while((s=IOIteratorNext(it))){inspect(s,listen_only);IOObjectRelease(s);}IOObjectRelease(it);
    printf("匹配所选设备 %u，已请求静默采集 %u。设备位置或序列号不符时跳过。\n",seen,ran);
    return failed || !ran || ferror(stdout);
}}
