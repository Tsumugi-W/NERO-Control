// In-process loopback for the native guard and Objective-C transfer path.
// Provides synthetic idle reports and immediate target tracking. No dynamics.
#ifdef NERO_METER_ONLY
#define NeroMotionMemory NeroMotionMeterMemory
#elif defined(NERO_LEFT_TRIAL)
#define NeroMotionMemory NeroMotionTrialMemory
#endif
@interface NeroMotionMemory : NSObject {
    int32_t q[7];
    unsigned index;
}
@property(nonatomic,strong) NSMutableArray<NSData *> *fifo;
@end
@implementation NeroMotionMemory
- (instancetype)init {
    self=[super init];
    if(self){
        self.fifo=[NSMutableArray array];
#ifdef NERO_FIXTURE_SEED
        int32_t seed[7]={NERO_FIXTURE_SEED};
#elif defined(NERO_BOUNDED_MOVE)
        int32_t seed[7]={130,81,-47,-18,10,-57,37}; // end of the synthetic three-step ramp
#else
        int32_t seed[7]={160,100,-58,-22,12,-70,45};
#endif
        memcpy(q,seed,sizeof(q));
    }
    return self;
}
- (BOOL)sendIORequestWithData:(NSMutableData *)data bytesTransferred:(NSUInteger *)n
           completionTimeout:(double)timeout error:(NSError **)err {
    (void)timeout;(void)err;
    if(data.length==20){
        const uint8_t *p=data.bytes;
        [self.fifo addObject:[data copy]];
        if(!memcmp(p,mq,20))[self.fifo addObject:[NSData dataWithBytes:mr length:20]];
        unsigned id=p[4]+p[5]*256u;
        if((id>=0x155 && id<=0x157) || id==0x170){
            int first=id==0x170?6:(id-0x155)*2;
            q[first]=motionValue(p+12);
            if(first<6)q[first+1]=motionValue(p+16);
        }
    }else if(self.fifo.count){
        memcpy(data.mutableBytes,self.fifo.firstObject.bytes,20);
        [self.fifo removeObjectAtIndex:0];
    }else{
        static const unsigned ids[]={0x2a1,0x2a5,0x2a6,0x2a7,0x2a9,0x251,0x252,0x253,
                       0x254,0x255,0x256,0x257,0x261,0x262,0x263,0x264,0x265,0x266,0x267};
        if(!index)FIXTURE_TICK(5500);
        unsigned k=ids[index];
        uint8_t p[20]={255,255,255,255,k&255,k>>8,0,0,8};
        if(!index){
#ifdef NERO_FIXTURE_STATUS
            static const uint8_t status[8]={NERO_FIXTURE_STATUS};
            memcpy(p+12,status,8);
#else
            p[12]=1;p[14]=1;
#endif
        }
        else if(index<5){
            for(unsigned j=(index-1)*2;j<2*index && j<7;j++){
                uint32_t v=htonl(q[j]);memcpy(p+12+4*(j%2),&v,4);
            }
        }else if(index<12){
            uint32_t v=htonl((int32_t)round(q[index-5]*M_PI/180.));memcpy(p+16,&v,4);
        }else{p[13]=238;p[17]=64;}
        memcpy(data.mutableBytes,p,20);
        index=(index+1)%19;
    }
    *n=20;return YES;
}
@end

__attribute__((visibility("default")))
int nero_motion_fixture(Visit visit){@autoreleasepool{
    (void)bench_interface;
    owner=getppid();
    __attribute__((objc_precise_lifetime)) NeroMotionMemory *pipe=[NeroMotionMemory new];
    Window w={.input=(__bridge void *)pipe,.output=(__bridge void *)pipe,.deadline=now()+5};
    w.proof.active=YES;
    int rc=visit(rx,tx,&w);
    return rc || w.fault || !w.submitted || w.proof.pending || !w.proof.reply ? -1:0;
}}
