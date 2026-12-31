// Standalone AppKit adapter check. Run without holding shortcut modifiers.
// clang -fobjc-arc -framework AppKit -framework CoreGraphics -framework CoreText -framework QuartzCore -framework UniformTypeIdentifiers desktop_tests.m -o input
#import "desktop.m"
#include <assert.h>

// No event injection or window server activation. The real adapter receives
// local key events, including releases waiting behind a long render.
@interface TestWindow : NSObject
@property BOOL active;
@end
@implementation TestWindow
- (NSView *)contentView { return nil; }
- (BOOL)isKeyWindow { return self.active; }
@end

@interface TestApp : NSObject
@end
@implementation TestApp
- (BOOL)isActive { return YES; }
- (NSEvent *)nextEventMatchingMask:(NSEventMask)mask untilDate:(NSDate *)date
                            inMode:(NSRunLoopMode)mode dequeue:(BOOL)dequeue {
    return nil;
}
@end

static NSEvent *movementKey(NSEventType type, BOOL repeat, NSTimeInterval age) {
    return [NSEvent keyEventWithType:type location:NSZeroPoint modifierFlags:0
          timestamp:NSProcessInfo.processInfo.systemUptime-age windowNumber:0
            context:nil characters:@"w" charactersIgnoringModifiers:@"w"
          isARepeat:repeat keyCode:13];
}

int main(void) {
    @autoreleasepool {
        TestWindow *host = [TestWindow new];
        host.active = YES;
        window = (NSWindow *)host;
        NSApp = (NSApplication *)[TestApp new];
        input = [NSMutableArray new];
        double event[12] = {0};
        translate(movementKey(NSEventTypeKeyDown,NO,1.0),event,NSZeroSize);
        assert(bst_movement() == 1);
        [input addObject:movementKey(NSEventTypeKeyUp,NO,0.01)];
        translate(movementKey(NSEventTypeKeyDown,YES,0.02),event,NSZeroSize);
        assert(bst_movement() == 0);
        translate(input.firstObject,event,NSZeroSize);
        [input removeAllObjects];
        assert(bst_movement() == 0);

        // One fresh tap produces exactly one frame of travel.
        translate(movementKey(NSEventTypeKeyDown,NO,0.02),event,NSZeroSize);
        translate(movementKey(NSEventTypeKeyUp,NO,0.01),event,NSZeroSize);
        assert(bst_movement() == 1);
        assert(bst_movement() == 0);

        translate(movementKey(NSEventTypeKeyDown,NO,0.01),event,NSZeroSize);
        host.active = NO;
        assert(bst_movement() == 0);
        host.active = YES;
        assert(bst_movement() == 0);
    }
    return 0;
}
