// Reusable macOS gs_usb (candleLight / CANable) USB-CAN driver using IOUSBHost.
// Compiled once on demand and loaded via ctypes. No hardcoded serials or USB ports.
#import <Foundation/Foundation.h>
#import <IOKit/IOKitLib.h>
#import <IOUSBHost/AppleUSBDescriptorParsing.h>
#import <IOUSBHost/IOUSBHost.h>
#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define GS_USB_VID 0x1d50
#define GS_USB_PID 0x606f

#define GS_BREQ_HOST_FORMAT   0
#define GS_BREQ_BITTIMING     1
#define GS_BREQ_MODE          2
#define GS_BREQ_BT_CONST      4
#define GS_BREQ_DEVICE_CONFIG 5

#define GS_CAN_MODE_RESET       0
#define GS_CAN_MODE_START       1
#define GS_CAN_MODE_LISTEN_ONLY 1

typedef struct {
    void *dev;      // retained IOUSBHostInterface*
    void *in_pipe;  // retained IOUSBHostPipe*
    void *out_pipe; // retained IOUSBHostPipe*
    unsigned in_mps;
    uint32_t bitrate;
    uint32_t location;
    char serial[128];
    atomic_bool closed;
    atomic_uint echo_seq;
} GsUsbHandle;

static double mono_now(void) {
    return clock_gettime_nsec_np(CLOCK_UPTIME_RAW) / 1e9;
}

static void set_err(char *buf, int len, const char *msg) {
    if (buf && len > 0) {
        snprintf(buf, (size_t)len, "%s", msg ? msg : "unknown error");
    }
}

static uint32_t io_prop_u32(io_service_t s, CFStringRef key) {
    CFTypeRef v = IORegistryEntryCreateCFProperty(s, key, kCFAllocatorDefault, 0);
    int32_t out = -1;
    if (v && CFGetTypeID(v) == CFNumberGetTypeID()) {
        CFNumberGetValue(v, kCFNumberSInt32Type, &out);
    }
    if (v) CFRelease(v);
    return (uint32_t)out;
}

static void io_prop_str(io_service_t s, CFStringRef key, char *out, size_t len) {
    out[0] = 0;
    CFTypeRef v = IORegistryEntryCreateCFProperty(s, key, kCFAllocatorDefault, 0);
    if (v && CFGetTypeID(v) == CFStringGetTypeID()) {
        CFStringGetCString(v, out, (CFIndex)len, kCFStringEncodingUTF8);
    }
    if (v) CFRelease(v);
}

static int compute_timing(const uint32_t *b, uint32_t rate, uint32_t *out) {
    if (!b[1] || b[1] > 500000000 || b[2] > b[3] || b[4] > b[5] ||
        b[3] > 512 || b[5] > 256 || b[6] < 1 || !b[7] || b[7] > b[8] ||
        b[8] > 65536 || b[9] < 1 || b[9] > 65536 || !rate) {
        return 0;
    }
    double target_sp = (rate >= 1000000) ? 0.75 : 0.875;
    double best = 1.0;
    int found = 0;
    for (uint32_t brp = b[7]; brp <= b[8]; brp += b[9]) {
        uint64_t div = (uint64_t)brp * rate;
        if (div > b[1] || b[1] % div) continue;
        uint32_t tq = (uint32_t)(b[1] / div);
        if (tq < 8 || tq > 512) continue;
        for (uint32_t s2 = b[4]; s2 <= b[5] && s2 + 2 < tq; s2++) {
            uint32_t s1 = tq - 1 - s2;
            if (s1 < 2 || s1 < b[2] || s1 > b[3] || !s2) continue;
            double sp = 1.0 - (double)s2 / tq;
            double loss = fabs(sp - target_sp);
            if (loss < best && loss < 0.05) {
                out[0] = s1 / 2;
                out[1] = s1 - out[0];
                out[2] = s2;
                out[3] = 1;
                out[4] = brp;
                best = loss;
                found = 1;
            }
        }
    }
    return found;
}

static BOOL ctrl_in(IOUSBHostInterface *dev, uint8_t req, uint16_t val, uint32_t *buf, uint16_t len) {
    IOUSBDeviceRequest r = {
        .bmRequestType = 0xc1, .bRequest = req, .wValue = val, .wIndex = 0, .wLength = len
    };
    NSMutableData *data = [NSMutableData dataWithLength:len];
    NSUInteger n = 0;
    NSError *err = nil;
    if (![dev sendDeviceRequest:r data:data bytesTransferred:&n completionTimeout:1.0 error:&err] || n != len) {
        return NO;
    }
    memcpy(buf, data.bytes, len);
    return YES;
}

static BOOL ctrl_out(IOUSBHostInterface *dev, uint8_t req, uint16_t val, const uint32_t *words, size_t count) {
    uint16_t len = (uint16_t)(count * 4);
    IOUSBDeviceRequest r = {
        .bmRequestType = 0x41, .bRequest = req, .wValue = val, .wIndex = 0, .wLength = len
    };
    NSMutableData *data = [NSMutableData dataWithBytes:words length:len];
    NSUInteger n = 0;
    NSError *err = nil;
    return [dev sendDeviceRequest:r data:data bytesTransferred:&n completionTimeout:1.0 error:&err] && n == len;
}

__attribute__((visibility("default")))
int gsusb_timing_test(void) {
    uint32_t cap[10] = {1, 48000000, 1, 16, 1, 8, 4, 1, 1024, 1};
    uint32_t out[5] = {0};
    for (uint32_t rate = 125000; rate <= 1000000; rate *= 2) {
        if (!compute_timing(cap, rate, out)) return -1;
        if (rate * out[4] * (1 + out[0] + out[1] + out[2]) != cap[1]) return -2;
    }
    if (compute_timing(cap, 123456, out)) return -3;
    return 0;
}

// Returns JSON array of detected gs_usb interfaces: [{"serial":"...","location":"..."}]
__attribute__((visibility("default")))
int gsusb_list(char *buf, int buf_len) {
    @autoreleasepool {
        if (!buf || buf_len < 4) return -1;
        io_iterator_t it = 0;
        if (IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOUSBHostInterface"), &it)) {
            snprintf(buf, (size_t)buf_len, "[]");
            return -1;
        }
        NSMutableArray *items = [NSMutableArray array];
        NSMutableSet *seen = [NSMutableSet set];
        io_service_t s = 0;
        while ((s = IOIteratorNext(it))) {
            uint32_t vid = io_prop_u32(s, CFSTR("idVendor"));
            uint32_t pid = io_prop_u32(s, CFSTR("idProduct"));
            uint32_t iface = io_prop_u32(s, CFSTR("bInterfaceNumber"));
            uint32_t cls = io_prop_u32(s, CFSTR("bInterfaceClass"));
            if (vid == GS_USB_VID && pid == GS_USB_PID && iface == 0 && cls == 255) {
                char sn[128] = {0};
                io_prop_str(s, CFSTR("USB Serial Number"), sn, sizeof(sn));
                uint32_t loc = io_prop_u32(s, CFSTR("locationID"));
                NSString *key = [NSString stringWithFormat:@"%s@%08x", sn, loc];
                if (![seen containsObject:key]) {
                    [seen addObject:key];
                    [items addObject:@{
                        @"serial": [NSString stringWithUTF8String:sn],
                        @"location": [NSString stringWithFormat:@"%08x", loc],
                    }];
                }
            }
            IOObjectRelease(s);
        }
        IOObjectRelease(it);
        NSData *json = [NSJSONSerialization dataWithJSONObject:items options:0 error:nil];
        if (!json || (int)json.length >= buf_len) {
            snprintf(buf, (size_t)buf_len, "[]");
            return -2;
        }
        memcpy(buf, json.bytes, json.length);
        buf[json.length] = 0;
        return (int)items.count;
    }
}

__attribute__((visibility("default")))
void *gsusb_open(const char *serial, uint32_t bitrate, int listen_only, char *err_buf, int err_len) {
    @autoreleasepool {
        if (!bitrate) bitrate = 1000000;
        io_iterator_t it = 0;
        if (IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOUSBHostInterface"), &it)) {
            set_err(err_buf, err_len, "IOKit 无法枚举 USB 设备");
            return NULL;
        }
        io_service_t matched = 0;
        char found_sn[128] = {0};
        uint32_t found_loc = 0;
        io_service_t s = 0;
        while ((s = IOIteratorNext(it))) {
            uint32_t vid = io_prop_u32(s, CFSTR("idVendor"));
            uint32_t pid = io_prop_u32(s, CFSTR("idProduct"));
            uint32_t iface = io_prop_u32(s, CFSTR("bInterfaceNumber"));
            uint32_t cls = io_prop_u32(s, CFSTR("bInterfaceClass"));
            if (vid == GS_USB_VID && pid == GS_USB_PID && iface == 0 && cls == 255) {
                char sn[128] = {0};
                io_prop_str(s, CFSTR("USB Serial Number"), sn, sizeof(sn));
                if (!serial || !serial[0] || strcmp(sn, serial) == 0) {
                    matched = s;
                    snprintf(found_sn, sizeof(found_sn), "%s", sn);
                    found_loc = io_prop_u32(s, CFSTR("locationID"));
                    break;
                }
            }
            IOObjectRelease(s);
        }
        IOObjectRelease(it);
        if (!matched) {
            set_err(err_buf, err_len, serial && serial[0]
                    ? "未找到指定序列号的 gs_usb 适配器" : "未找到任何 gs_usb 适配器");
            return NULL;
        }

        NSError *err = nil;
        IOUSBHostInterface *dev = [[IOUSBHostInterface alloc] initWithIOService:matched
                                                                        options:IOUSBHostObjectInitOptionsNone
                                                                          queue:nil
                                                                          error:&err
                                                                interestHandler:nil];
        IOObjectRelease(matched);
        if (!dev) {
            set_err(err_buf, err_len, err ? err.localizedDescription.UTF8String : "无法打开 USB 接口");
            return NULL;
        }

        // Parse Bulk IN / OUT endpoints (default gs_usb: 0x81 IN, 0x02 OUT).
        uint8_t in_addr = 0x81, out_addr = 0x02;
        unsigned in_mps = 32;
        if (dev.configurationDescriptor) {
            const uint8_t *d = (const uint8_t *)dev.configurationDescriptor;
            unsigned total = dev.configurationDescriptor->wTotalLength;
            BOOL active = NO;
            for (unsigned off = 0; off + 2 <= total && total <= 4096;) {
                unsigned sz = d[off], type = d[off + 1];
                if (sz < 2 || off + sz > total) break;
                if (type == 4 && sz >= 9) active = (d[off + 2] == 0 && d[off + 3] == 0);
                if (active && type == 5 && sz >= 7) {
                    uint8_t addr = d[off + 2];
                    uint8_t xfer = d[off + 3] & 3;
                    unsigned mps = d[off + 4] + 256u * d[off + 5];
                    if (xfer == 2) {
                        if (addr & 0x80) { in_addr = addr; if (mps >= 20 && mps <= 512) in_mps = mps; }
                        else { out_addr = addr; }
                    }
                }
                off += sz;
            }
        }

        IOUSBHostPipe *in_pipe = [dev copyPipeWithAddress:in_addr error:&err];
        IOUSBHostPipe *out_pipe = [dev copyPipeWithAddress:out_addr error:&err];
        if (!in_pipe || !out_pipe) {
            [dev destroy];
            set_err(err_buf, err_len, "无法打开 USB Bulk IN/OUT 管道");
            return NULL;
        }

        uint32_t cfg[3] = {0}, bt_const[10] = {0}, bt[5] = {0};
        if (!ctrl_in(dev, GS_BREQ_DEVICE_CONFIG, 1, cfg, 12) ||
            !ctrl_in(dev, GS_BREQ_BT_CONST, 0, bt_const, 40)) {
            [dev destroy];
            set_err(err_buf, err_len, "读取 gs_usb 设备配置或位率参数失败");
            return NULL;
        }
        if (!compute_timing(bt_const, bitrate, bt)) {
            [dev destroy];
            set_err(err_buf, err_len, "适配器不支持目标 CAN 位率");
            return NULL;
        }

        // Best-effort reset first in case a previous process exited abruptly.
        const uint32_t stop_cmd[2] = {GS_CAN_MODE_RESET, 0};
        ctrl_out(dev, GS_BREQ_MODE, 0, stop_cmd, 2);

        const uint32_t fmt = 0xbeef;
        const uint32_t start_cmd[2] = {GS_CAN_MODE_START, listen_only ? GS_CAN_MODE_LISTEN_ONLY : 0u};
        if (!ctrl_out(dev, GS_BREQ_HOST_FORMAT, 1, &fmt, 1) ||
            !ctrl_out(dev, GS_BREQ_BITTIMING, 0, bt, 5) ||
            !ctrl_out(dev, GS_BREQ_MODE, 0, start_cmd, 2)) {
            [dev destroy];
            set_err(err_buf, err_len, "gs_usb 启动 CAN 通道失败");
            return NULL;
        }

        GsUsbHandle *h = (GsUsbHandle *)calloc(1, sizeof(GsUsbHandle));
        if (!h) {
            ctrl_out(dev, GS_BREQ_MODE, 0, stop_cmd, 2);
            [dev destroy];
            set_err(err_buf, err_len, "内存不足");
            return NULL;
        }
        h->dev = (__bridge_retained void *)dev;
        h->in_pipe = (__bridge_retained void *)in_pipe;
        h->out_pipe = (__bridge_retained void *)out_pipe;
        h->in_mps = in_mps;
        h->bitrate = bitrate;
        h->location = found_loc;
        snprintf(h->serial, sizeof(h->serial), "%s", found_sn);
        atomic_init(&h->closed, false);
        atomic_init(&h->echo_seq, 0);
        return h;
    }
}

__attribute__((visibility("default")))
int gsusb_send(void *handle, uint32_t can_id, const uint8_t *data, uint8_t dlc, double timeout_s) {
    @autoreleasepool {
        GsUsbHandle *h = (GsUsbHandle *)handle;
        if (!h || atomic_load(&h->closed) || dlc > 8 || (dlc > 0 && !data)) return -1;
        uint8_t frame[20] = {0};
        uint32_t echo = atomic_fetch_add(&h->echo_seq, 1) & 0x7u;
        memcpy(frame, &echo, 4);
        memcpy(frame + 4, &can_id, 4);
        frame[8] = dlc;
        if (dlc > 0) memcpy(frame + 12, data, dlc);

        IOUSBHostPipe *out = (__bridge IOUSBHostPipe *)h->out_pipe;
        NSMutableData *pkt = [NSMutableData dataWithBytes:frame length:20];
        NSUInteger transferred = 0;
        NSError *err = nil;
        double tmo = (timeout_s > 0.001) ? timeout_s : 0.2;
        if (![out sendIORequestWithData:pkt bytesTransferred:&transferred completionTimeout:tmo error:&err] ||
            transferred != 20) {
            return -2;
        }
        return 0;
    }
}

// Returns: 1 = frame received, 0 = timeout, <0 = error / closed
__attribute__((visibility("default")))
int gsusb_recv(void *handle, uint32_t *can_id, uint8_t *data, uint8_t *dlc,
               uint32_t *echo_id, uint8_t *flags, double *timestamp, double timeout_s) {
    @autoreleasepool {
        GsUsbHandle *h = (GsUsbHandle *)handle;
        if (!h || atomic_load(&h->closed)) return -1;
        IOUSBHostPipe *in = (__bridge IOUSBHostPipe *)h->in_pipe;
        NSMutableData *buf = [NSMutableData dataWithLength:h->in_mps];
        NSUInteger n = 0;
        NSError *err = nil;
        double tmo = (timeout_s > 0.001) ? timeout_s : 0.1;
        if (![in sendIORequestWithData:buf bytesTransferred:&n completionTimeout:tmo error:&err]) {
            if (atomic_load(&h->closed)) return -1;
            if (err && n == 0 && (err.code == kIOReturnTimeout || (uint32_t)err.code == 0xe0004051)) {
                return 0;
            }
            return -2;
        }
        if (n < 20) return -3;
        const uint8_t *p = (const uint8_t *)buf.bytes;
        uint32_t eid = 0, cid = 0;
        memcpy(&eid, p, 4);
        memcpy(&cid, p + 4, 4);
        if (echo_id) *echo_id = eid;
        if (can_id) *can_id = cid;
        if (dlc) *dlc = p[8] <= 8 ? p[8] : 8;
        if (flags) *flags = p[10];
        if (data) memcpy(data, p + 12, 8);
        if (timestamp) *timestamp = mono_now();
        return 1;
    }
}

__attribute__((visibility("default")))
int gsusb_close(void *handle) {
    @autoreleasepool {
        GsUsbHandle *h = (GsUsbHandle *)handle;
        if (!h) return 0;
        if (atomic_exchange(&h->closed, true)) return 0;
        IOUSBHostInterface *dev = (__bridge_transfer IOUSBHostInterface *)h->dev;
        IOUSBHostPipe *in_pipe = (__bridge_transfer IOUSBHostPipe *)h->in_pipe;
        IOUSBHostPipe *out_pipe = (__bridge_transfer IOUSBHostPipe *)h->out_pipe;
        NSError *err = nil;
        [in_pipe abortWithError:&err];
        [out_pipe abortWithError:&err];
        const uint32_t stop_cmd[2] = {GS_CAN_MODE_RESET, 0};
        ctrl_out(dev, GS_BREQ_MODE, 0, stop_cmd, 2);
        [dev destroy];
        (void)in_pipe;
        (void)out_pipe;
        free(h);
        return 0;
    }
}
