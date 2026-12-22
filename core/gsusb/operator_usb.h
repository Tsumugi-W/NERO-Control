// Each native operator build accepts exactly one fixed pair of arm ports.
// No numeric addresses from the caller, no chassis transport.
#ifndef NERO_OPERATOR_USB_H
#define NERO_OPERATOR_USB_H
#if defined(NERO_USB_STANDARD) == defined(NERO_USB_DOCK)
#error Select exactly one registered operator USB layout
#endif
#if defined(NERO_USB_DOCK)
#define NERO_LEFT_USB  0x72100000
#define NERO_RIGHT_USB 0x72200000
#define NERO_LEFT_TEXT "72100000"
#define NERO_RIGHT_TEXT "72200000"
#else
#define NERO_LEFT_USB  0x71100000
#define NERO_RIGHT_USB 0x71200000
#define NERO_LEFT_TEXT "71100000"
#define NERO_RIGHT_TEXT "71200000"
#endif
#endif
