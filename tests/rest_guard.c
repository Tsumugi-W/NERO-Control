// Exercise the exact native guard in RAM. This translation unit has no USB/IOKit API.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <arpa/inet.h>
#define BOOL int
#define YES 1
#define NO 0
#define MIN(a,b) ((a)<(b)?(a):(b))
#define MAX(a,b) ((a)>(b)?(a):(b))
#define NERO_LEFT_V121
#define NERO_OPERATOR_V121
#define NERO_DIRECT_JOINT
#define NERO_LEFT_DELTA_OBSERVE
#define NERO_REPLY_BYTES 2,17,17,17,17,17,1,22
#define NERO_PORT_LOCATION 1
#define BENCH_LOCATION 1
#define RATE 1000000
#ifndef NERO_METER_ONLY
#define NERO_SDK_PERCENT 1
#define NERO_BOUNDED_MOVE
#define NERO_PLAN_TARGET 93000,90000,15000,2000,-3000,-18000,16000
#endif
#include "../core/gsusb/left_motion_guard.h"
static LeftEvidence sample;
void reset_sample(void){ sample=(LeftEvidence){.active=YES}; }
int observe_only(unsigned sent,const uint8_t *p,double t){
    return left_observe(&sample,sent,p,t) ? 0 : sample.reason;
}
int approval_only(unsigned sent,const uint8_t *p,double t){
    return left_accept(&sample,sent,p,t);
}
int proof_state(void){return sample.verified?2:sample.pulse?1:0;}
