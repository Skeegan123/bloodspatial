// Run with sh tools/macos/test-input.sh from the repository root.
#import "desktop.m"
#include <assert.h>

// Track real AppKit button actions without minimizing or changing Spaces.
@interface ButtonTarget : NSObject
@property NSUInteger count;
@property NSButton *sender;
@end
@implementation ButtonTarget
- (void)pressed:(NSButton *)sender { self.count++; self.sender = sender; }
@end

static NSPoint center(NSButton *button) {
    assert(button && button.enabled);
    return [button convertPoint:NSMakePoint(NSMidX(button.bounds), NSMidY(button.bounds)) toView:nil];
}

static void click(NSPoint point) {
    // Prepend in reverse order to this process's queue only. A direct
    // performClick: would bypass the mouse-up routing we need to test.
    for (int down = 0; down <= 1; ++down) {
        NSEvent *e = [NSEvent mouseEventWithType:down ? NSEventTypeLeftMouseDown : NSEventTypeLeftMouseUp
            location:point modifierFlags:0 timestamp:NSProcessInfo.processInfo.systemUptime
            windowNumber:window.windowNumber context:nil eventNumber:1 clickCount:1 pressure:down];
        [NSApp postEvent:e atStart:YES];
    }
}

int main(void) {
    @autoreleasepool {
        start_app(YES);
        input = [NSMutableArray new];
        window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,800,540)
            styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
            backing:NSBackingStoreBuffered defer:NO];
        window.releasedWhenClosed = NO;
        window.collectionBehavior = NSWindowCollectionBehaviorFullScreenPrimary;
        window.tabbingMode = NSWindowTabbingModeDisallowed;
        window.contentView = [[StudioContent alloc] initWithFrame:window.contentView.bounds];
        window.delegate = delegate;
        // AppKit only tracks clicks for an ordered window. Keep it invisible.
        window.alphaValue = 0;
        [window orderBack:nil];
        [window layoutIfNeeded];

        double event[12];
        ButtonTarget *target = [ButtonTarget new];
        for (NSButton *button in @[[window standardWindowButton:NSWindowZoomButton],
                                   [window standardWindowButton:NSWindowMiniaturizeButton]]) {
            button.target = target;
            button.action = @selector(pressed:);
            target.count = 0;
            click(center(button));
            assert(bst_next(event,12,0) == 0);
            assert(target.count == 1 && target.sender == button);
        }

        // The real close delegate lets Blood handle unsaved work first.
        click(center([window standardWindowButton:NSWindowCloseButton]));
        assert(bst_next(event,12,0) == 9);
        assert(bst_next(event,12,0) == 0 && window.visible);

        click(NSMakePoint(100,200));
        assert(bst_next(event,12,0) == 1 && event[0] == 100 && event[1] == event[10]-200);
        assert(bst_next(event,12,0) == 2 && event[0] == 100 && event[1] == event[10]-200);
        assert(bst_next(event,12,0) == 0);
        bst_close();
    }
    return 0;
}
