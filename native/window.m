// Lightweight Cocoa + WKWebView shell communicating with Python over stdio JSON lines.
#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>
#import <stdio.h>

@interface Panel : NSObject <NSApplicationDelegate, NSWindowDelegate, WKScriptMessageHandler, WKNavigationDelegate>
@property(strong) NSWindow *window;
@property(strong) WKWebView *web;
@property(strong) NSURL *index;
@property(copy) NSString *capture;
@end

@implementation Panel
- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    (void)notification;
    NSArray *args = NSProcessInfo.processInfo.arguments;
    self.index = [NSURL fileURLWithPath:args[1]];
    if (args.count == 3) self.capture = args[2];
    NSRect v = NSScreen.mainScreen.visibleFrame;
    NSRect r = NSMakeRect(0, 0, MIN(1390, v.size.width - 28), MIN(884, v.size.height - 58));
    if (self.capture) r = NSMakeRect(0, 0, 1390, 884);
    self.window = [[NSWindow alloc]
        initWithContentRect:r
                  styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                            NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
                    backing:NSBackingStoreBuffered
                      defer:NO];
    NSString *version = NSProcessInfo.processInfo.environment[@"NERO_CONTROL_VERSION"];
    self.window.title = version ? [@"NERO Control " stringByAppendingString:version] : @"NERO Control";
    self.window.releasedWhenClosed = NO;
    self.window.minSize = NSMakeSize(1020, 690);
    self.window.delegate = self;

    WKWebViewConfiguration *cfg = [WKWebViewConfiguration new];
    [cfg.userContentController addScriptMessageHandler:self name:@"nero"];
    cfg.websiteDataStore = [WKWebsiteDataStore nonPersistentDataStore];
    if (self.capture) {
        WKUserScript *test = [[WKUserScript alloc]
            initWithSource:@"window.selfTesting=true"
             injectionTime:WKUserScriptInjectionTimeAtDocumentStart
          forMainFrameOnly:YES];
        [cfg.userContentController addUserScript:test];
    }
    self.web = [[WKWebView alloc] initWithFrame:r configuration:cfg];
    self.web.navigationDelegate = self;
    self.window.contentView = self.web;
    [self.window center];
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    [self.web loadFileURL:self.index allowingReadAccessToURL:self.index.URLByDeletingLastPathComponent];
    [self readReplies];
}

- (void)webView:(WKWebView *)webView
    decidePolicyForNavigationAction:(WKNavigationAction *)action
                    decisionHandler:(void (^)(WKNavigationActionPolicy))decisionHandler {
    (void)webView;
    NSURL *u = action.request.URL;
    decisionHandler((u.isFileURL && [u.path isEqualToString:self.index.path] && action.targetFrame.isMainFrame)
                        ? WKNavigationActionPolicyAllow
                        : WKNavigationActionPolicyCancel);
}

- (void)readReplies {
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        char *line = NULL;
        size_t size = 0;
        while (getline(&line, &size, stdin) > 0) {
            @autoreleasepool {
                NSString *message = [NSString stringWithUTF8String:line];
                if (!message) continue;
                dispatch_async(dispatch_get_main_queue(), ^{
                    [self.web evaluateJavaScript:[NSString stringWithFormat:@"window.receive(%@)", message]
                               completionHandler:^(id result, NSError *error) {
                                   (void)result;
                                   if (error) fprintf(stderr, "UI: %s\n", error.description.UTF8String);
                               }];
                });
            }
        }
        free(line);
        dispatch_async(dispatch_get_main_queue(), ^{ [NSApp terminate:nil]; });
    });
}

- (void)userContentController:(WKUserContentController *)controller
      didReceiveScriptMessage:(WKScriptMessage *)message {
    (void)controller;
    if (!message.frameInfo.isMainFrame || ![message.body isKindOfClass:NSDictionary.class]) return;
    NSDictionary *req = message.body;
    if (self.capture && [req[@"kind"] isEqual:@"capture"]) {
        [self.web takeSnapshotWithConfiguration:nil
                              completionHandler:^(NSImage *img, NSError *err) {
                                  (void)err;
                                  NSBitmapImageRep *bitmap = [NSBitmapImageRep imageRepWithData:img.TIFFRepresentation];
                                  NSData *data = [bitmap representationUsingType:NSBitmapImageFileTypePNG
                                                                      properties:@{}];
                                  if (!data || ![data writeToFile:self.capture atomically:YES]) exit(3);
                                  [self.web evaluateJavaScript:@"window.exercise()" completionHandler:nil];
                              }];
        return;
    }
    if (self.capture && [req[@"kind"] isEqual:@"finished"]) {
        fprintf(stderr, "%s\n", [req[@"result"] description].UTF8String);
        exit([req[@"result"] isEqual:@"UI PASS"] ? 0 : 4);
    }
    NSData *json = [NSJSONSerialization dataWithJSONObject:req options:0 error:nil];
    if (!json || json.length > 4096) return;
    fwrite(json.bytes, 1, json.length, stdout);
    fputc('\n', stdout);
    fflush(stdout);
}

- (void)windowDidResignKey:(NSNotification *)notification {
    (void)notification;
    [self.web evaluateJavaScript:@"window.cancelNeroPress?.()" completionHandler:nil];
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)sender {
    (void)sender;
    return YES;
}
@end

int main(int argc, const char **argv) {
    (void)argv;
    @autoreleasepool {
        if (argc < 2 || argc > 3) return 2;
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        NSMenu *main = [NSMenu new];
        NSMenu *app = [NSMenu new];
        [app addItemWithTitle:@"退出 NERO Control" action:@selector(terminate:) keyEquivalent:@"q"];
        [[main addItemWithTitle:@"NERO" action:nil keyEquivalent:@""] setSubmenu:app];
        NSMenu *edit = [[NSMenu alloc] initWithTitle:@"编辑"];
        [edit addItemWithTitle:@"撤销" action:@selector(undo:) keyEquivalent:@"z"];
        [edit addItemWithTitle:@"剪切" action:@selector(cut:) keyEquivalent:@"x"];
        [edit addItemWithTitle:@"复制" action:@selector(copy:) keyEquivalent:@"c"];
        [edit addItemWithTitle:@"粘贴" action:@selector(paste:) keyEquivalent:@"v"];
        [edit addItemWithTitle:@"全选" action:@selector(selectAll:) keyEquivalent:@"a"];
        [[main addItemWithTitle:@"编辑" action:nil keyEquivalent:@""] setSubmenu:edit];
        NSApp.mainMenu = main;
        Panel *panel = [Panel new];
        NSApp.delegate = panel;
        [NSApp run];
    }
    return 0;
}
