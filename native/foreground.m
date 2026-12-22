// Verify the visible operator belongs to the private child of this app.
#import <Cocoa/Cocoa.h>
int nero_front(int expected) {
    @autoreleasepool {
        NSRunningApplication *active = NSWorkspace.sharedWorkspace.frontmostApplication;
        return active && !active.terminated && !active.hidden && active.processIdentifier == expected;
    }
}
