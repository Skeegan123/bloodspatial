// Main-thread host. All layout, hit testing and commands live in Blood.
// A bitmap also backs the memory host so snapshots use the same drawing path.
#import <AppKit/AppKit.h>
#import <QuartzCore/QuartzCore.h>
#import <sys/resource.h>

static NSWindow *window;
static CGContextRef bitmap;
static CGColorSpaceRef space;
static size_t width, height;
static double scale;
static bool closed;
static NSInteger projectCommand;
static NSString *droppedPath;
static NSGraphicsContext *saved;
static uint32_t held, pressed;
static NSMutableArray<NSEvent *> *input;
static CGKeyCode movementCodes[6];
static NSTimeInterval pressedAt[6];
static const NSEventModifierFlags shortcuts = NSEventModifierFlagCommand |
    NSEventModifierFlagControl | NSEventModifierFlagOption;

static NSInteger drop_command(NSString *path) {
    if ([path.pathExtension.lowercaseString isEqualToString:@"insv"]) return 5;
    BOOL dir = NO;
    return [NSFileManager.defaultManager fileExistsAtPath:path isDirectory:&dir] && dir ? 6 : 0;
}

static BOOL accept_path(NSString *path) {
    NSInteger command = drop_command(path);
    if (!command) return NO;
    droppedPath = [path copy];
    projectCommand = command;
    return YES;
}

// Blood publishes the visible actions in paint order. Keep objects alive
// across identical paints so assistive clients can retain their targets.
@interface StudioButton : NSAccessibilityElement
@end
static NSArray<NSAccessibilityElement *> *controls;
static NSMutableArray<NSAccessibilityElement *> *nextControls;
static StudioButton *invoked;
static NSAccessibilityElement *focused, *nextFocused;
@implementation StudioButton
- (BOOL)accessibilityPerformPress {
    if (!window || NSApp.modalWindow || invoked || ![controls containsObject:self]) return NO;
    // Do not enter a modal file chooser in the middle of an AX callback.
    invoked = self;
    return YES;
}
@end

@interface StudioContent : NSView
@property(nonatomic, copy) NSArray<NSValue *> *numberFields;
@end
@implementation StudioContent
- (void)resetCursorRects {
    [super resetCursorRects];
    for (NSValue *field in self.numberFields)
        [self addCursorRect:field.rectValue cursor:NSCursor.IBeamCursor];
}
- (BOOL)acceptsFirstResponder { return YES; }
- (BOOL)isAccessibilityElement { return YES; }
- (NSAccessibilityRole)accessibilityRole { return NSAccessibilityGroupRole; }
- (NSArray *)accessibilityChildren { return controls; }
- (id)accessibilityFocusedUIElement { return focused ?: self; }
- (id)accessibilityHitTest:(NSPoint)point {
    for (NSAccessibilityElement *element in controls.reverseObjectEnumerator)
        if (NSPointInRect(point,element.accessibilityFrame)) return element;
    return self;
}
- (BOOL)acceptsFirstMouse:(NSEvent *)event { return YES; }

// Only events delivered to the content view belong to the canvas. AppKit
// must process activation, title-bar tracking, menus and sheets first.
- (void)mouseDown:(NSEvent *)e {
    [self.window makeFirstResponder:self];
    [input addObject:e];
}
- (void)rightMouseDown:(NSEvent *)e { [self mouseDown:e]; }
- (void)otherMouseDown:(NSEvent *)e { [self mouseDown:e]; }
- (void)mouseUp:(NSEvent *)e { [input addObject:e]; }
- (void)rightMouseUp:(NSEvent *)e { [input addObject:e]; }
- (void)otherMouseUp:(NSEvent *)e { [input addObject:e]; }
- (void)mouseDragged:(NSEvent *)e { [input addObject:e]; }
- (void)rightMouseDragged:(NSEvent *)e { [input addObject:e]; }
- (void)otherMouseDragged:(NSEvent *)e { [input addObject:e]; }
- (void)mouseMoved:(NSEvent *)e { [input addObject:e]; }
- (void)scrollWheel:(NSEvent *)e { [input addObject:e]; }
- (void)magnifyWithEvent:(NSEvent *)e { [input addObject:e]; }
- (void)keyDown:(NSEvent *)e { [input addObject:e]; }
- (void)keyUp:(NSEvent *)e { [input addObject:e]; }
- (void)flagsChanged:(NSEvent *)e { [input addObject:e]; }
- (NSURL *)fileFrom:(id<NSDraggingInfo>)sender {
    NSArray *urls = [sender.draggingPasteboard readObjectsForClasses:@[NSURL.class]
        options:@{NSPasteboardURLReadingFileURLsOnlyKey:@YES}];
    return urls.count == 1 ? urls.firstObject : nil;
}
- (NSDragOperation)draggingEntered:(id<NSDraggingInfo>)sender {
    NSURL *url = [self fileFrom:sender];
    return url && drop_command(url.path) ? NSDragOperationCopy : NSDragOperationNone;
}
- (BOOL)performDragOperation:(id<NSDraggingInfo>)sender {
    NSURL *url = [self fileFrom:sender];
    return url && accept_path(url.path);
}
@end

@interface StudioDelegate : NSObject <NSWindowDelegate, NSApplicationDelegate, NSOpenSavePanelDelegate>
@end
@implementation StudioDelegate
- (BOOL)windowShouldClose:(NSWindow *)sender { held = pressed = 0; invoked = nil; closed = true; return NO; }
- (void)windowDidResignKey:(NSNotification *)note {
    held = pressed = 0;
    [input removeAllObjects];
}
- (void)windowDidBecomeKey:(NSNotification *)note {
    if (!window.firstResponder || window.firstResponder == window)
        [window makeFirstResponder:window.contentView];
}
- (void)applicationDidResignActive:(NSNotification *)note { held = pressed = 0; }
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    // The Blood loop confirms unsaved edits and reaps an owned solver.
    held = pressed = 0; closed = true;
    return NSTerminateCancel;
}
- (void)project:(NSMenuItem *)sender { projectCommand = sender.tag; held = pressed = 0; }
- (NSString *)panel:(id)sender userEnteredFilename:(NSString *)filename confirmed:(BOOL)confirmed {
    NSSavePanel *panel = sender;
    NSURL *url = [panel.directoryURL URLByAppendingPathComponent:filename];
    if (confirmed && url && [NSFileManager.defaultManager fileExistsAtPath:url.path]) {
        panel.message = @"That name is already in use. Choose a new .ply file.";
        return nil;
    }
    return filename;
}
- (void)application:(NSApplication *)application openFiles:(NSArray<NSString *> *)files {
    BOOL ok = files.count == 1 && accept_path(files.firstObject);
    [application replyToOpenOrPrint:ok ? NSApplicationDelegateReplySuccess : NSApplicationDelegateReplyFailure];
}
- (void)releaseNotes:(id)sender {
    [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:@"https://github.com/Skeegan123/bloodspatial/releases"]];
}
@end
static StudioDelegate *delegate;

static NSString *utf8(const uint8_t *p, size_t n) {
    return [[NSString alloc] initWithBytes:p length:n encoding:NSUTF8StringEncoding] ?: @"";
}

static uint64_t copy_utf8(NSString *text, uint8_t *out, size_t n, uint64_t empty) {
    NSData *data = [text dataUsingEncoding:NSUTF8StringEncoding];
    if (!data.length) return empty;
    if (data.length <= n) memcpy(out,data.bytes,data.length);
    return data.length;
}

// Loading an SF Symbol registers the process with WindowServer. An
// offscreen capture must also work in a session without that service.
uint32_t bst_system_icons(void) { return window != nil; }

void bst_control(const uint8_t *key, size_t k, const uint8_t *name, size_t n,
                 double x, double y, double w, double h, uint32_t flags) {
    @autoreleasepool {
        if (!window || !nextControls || !n) return;
        NSString *identifier = utf8(key,k), *caption = utf8(name,n);
        NSUInteger i = nextControls.count;
        BOOL text = (flags & 4) != 0;
        NSAccessibilityElement *item = i < controls.count ? controls[i] : nil;
        if (![item.accessibilityIdentifier isEqualToString:identifier] ||
            (!text && ![item.accessibilityLabel isEqualToString:caption])) {
            item = text ? [NSAccessibilityElement new] : [StudioButton new];
            item.accessibilityParent = window.contentView;
            item.accessibilityIdentifier = identifier;
            item.accessibilityRole = text ? NSAccessibilityStaticTextRole : NSAccessibilityButtonRole;
            if (!text) item.accessibilityLabel = caption;
        }
        item.accessibilityEnabled = YES;
        if (text) item.accessibilityValue = caption;
        item.accessibilityFrameInParentSpace = NSMakeRect(x,window.contentView.bounds.size.height-y-h,w,h);
        item.accessibilitySelected = (flags & 1) != 0;
        item.accessibilityFocused = (flags & 2) != 0;
        if (flags & 2) nextFocused = item;
        [nextControls addObject:item];
    }
}

uint32_t bst_share(const uint8_t *bytes, size_t n, uint32_t reveal) {
    @autoreleasepool {
        NSString *text = utf8(bytes,n);
        if (!text.length) return 0;
        if (reveal) {
            NSURL *url = [NSURL fileURLWithPath:text];
            [NSWorkspace.sharedWorkspace activateFileViewerSelectingURLs:@[url]];
            return 1;
        }
        NSPasteboard *board = NSPasteboard.generalPasteboard;
        [board clearContents];
        return [board setString:text forType:NSPasteboardTypeString];
    }
}

void bst_title(const uint8_t *text, size_t n) {
    @autoreleasepool {
        if (!window) return;
        window.title = n ? [utf8(text,n) stringByAppendingString:@" — BloodSpatial Studio"] : @"BloodSpatial Studio";
    }
}

// A modal panel can leave no key window, in particular when the action
// was invoked by an accessibility client while Studio was inactive.
static NSModalResponse finish_modal(NSModalResponse response) {
    [input removeAllObjects];
    held = pressed = 0;
    if (!closed && window.visible && !window.miniaturized) {
        [window makeKeyWindow];
        [window makeMainWindow];
        [window makeFirstResponder:window.contentView];
        [NSApp updateWindows];
    }
    return response;
}

uint64_t bst_rename(const uint8_t *name, size_t len, uint8_t *out, size_t n) {
    @autoreleasepool {
        if (!window) return 0;
        held = pressed = 0;
        NSAlert *alert = [NSAlert new];
        alert.messageText = @"Project name";
        alert.informativeText = @"Choose a name for this project in Studio.";
        NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(0,0,310,25)];
        field.stringValue = utf8(name,len);
        field.placeholderString = @"Project name";
        alert.accessoryView = field;
        [alert addButtonWithTitle:@"Save"];
        [alert addButtonWithTitle:@"Cancel"];
        alert.window.initialFirstResponder = field;
        if (finish_modal([alert runModal]) != NSAlertFirstButtonReturn) return 0;
        return copy_utf8(field.stringValue,out,n,UINT64_MAX);
    }
}

static NSMenu *group(NSString *title) {
    NSMenuItem *item = [NSApp.mainMenu addItemWithTitle:title action:nil keyEquivalent:@""];
    item.submenu = [[NSMenu alloc] initWithTitle:title];
    return item.submenu;
}

static void install_menus(void) {
    NSApp.mainMenu = [NSMenu new];
    NSMenu *app = group(@"BloodSpatial Studio");
    [app addItemWithTitle:@"About BloodSpatial Studio" action:@selector(orderFrontStandardAboutPanel:) keyEquivalent:@""];
    [app addItemWithTitle:@"Releases on GitHub…" action:@selector(releaseNotes:) keyEquivalent:@""].target = delegate;
    [app addItem:NSMenuItem.separatorItem];
    [app addItemWithTitle:@"Hide BloodSpatial Studio" action:@selector(hide:) keyEquivalent:@"h"];
    [app addItemWithTitle:@"Hide Others" action:@selector(hideOtherApplications:) keyEquivalent:@"h"].keyEquivalentModifierMask =
        NSEventModifierFlagOption | NSEventModifierFlagCommand;
    [app addItemWithTitle:@"Show All" action:@selector(unhideAllApplications:) keyEquivalent:@""];
    [app addItem:NSMenuItem.separatorItem];
    [app addItemWithTitle:@"Quit BloodSpatial Studio" action:@selector(terminate:) keyEquivalent:@"q"];

    NSMenu *file = group(@"File");
    NSArray *titles = @[@"Projects", @"New Walk…", @"Open Project…", @"Rename Project…"];
    NSArray *keys = @[@"O", @"n", @"o", @"R"];
    for (NSUInteger i = 0; i < titles.count; i++) {
        NSMenuItem *item = [file addItemWithTitle:titles[i] action:@selector(project:) keyEquivalent:keys[i]];
        item.target = delegate;
        item.tag = i + 1;
    }
    [file addItem:NSMenuItem.separatorItem];
    [file addItemWithTitle:@"Close Window" action:@selector(performClose:) keyEquivalent:@"w"];
    NSMenu *edit = group(@"Edit");
    [edit addItemWithTitle:@"Undo" action:@selector(undo:) keyEquivalent:@"z"];
    [edit addItem:NSMenuItem.separatorItem];
    [edit addItemWithTitle:@"Cut" action:@selector(cut:) keyEquivalent:@"x"];
    [edit addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];
    [edit addItemWithTitle:@"Paste" action:@selector(paste:) keyEquivalent:@"v"];
    [edit addItemWithTitle:@"Select All" action:@selector(selectAll:) keyEquivalent:@"a"];
    NSMenu *view = group(@"View");
    [view addItemWithTitle:@"Enter Full Screen" action:@selector(toggleFullScreen:) keyEquivalent:@"f"].keyEquivalentModifierMask =
        NSEventModifierFlagControl | NSEventModifierFlagCommand;
    NSMenu *windows = group(@"Window");
    [windows addItemWithTitle:@"Minimize" action:@selector(performMiniaturize:) keyEquivalent:@"m"];
    [windows addItemWithTitle:@"Zoom" action:@selector(performZoom:) keyEquivalent:@""];
    NSApp.windowsMenu = windows;
}

static void start_app(BOOL probe) {
    static BOOL launched;
    if (launched) return;
    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:probe ? NSApplicationActivationPolicyAccessory : NSApplicationActivationPolicyRegular];
    delegate = [StudioDelegate new];
    NSApp.delegate = delegate;
    install_menus();
    [NSApp finishLaunching];
    launched = YES;
}

int32_t bst_open(double w, double h, uint32_t mode) {
    @autoreleasepool {
        closed = false;
        projectCommand = 0;
        space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
        if (!mode) return 1;
        BOOL probe = mode == 2;
        start_app(probe);
        NSSize room = NSScreen.mainScreen.visibleFrame.size;
        NSRect rect = NSMakeRect(0, 0, MIN(w,room.width-12), MIN(h,room.height-44));
        NSUInteger flags = NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
            NSWindowStyleMaskResizable | NSWindowStyleMaskMiniaturizable;
        window = [[NSWindow alloc] initWithContentRect:rect styleMask:flags backing:NSBackingStoreBuffered defer:NO];
        if (!window) return 0;
        window.releasedWhenClosed = NO;
        window.collectionBehavior = NSWindowCollectionBehaviorFullScreenPrimary;
        window.tabbingMode = NSWindowTabbingModeDisallowed;
        window.title = @"BloodSpatial Studio";
        window.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
        window.contentMinSize = NSMakeSize(800,540);
        window.acceptsMouseMovedEvents = YES;
        input = [NSMutableArray new];
        window.contentView = [[StudioContent alloc] initWithFrame:window.contentView.bounds];
        window.initialFirstResponder = window.contentView;
        [window makeFirstResponder:window.contentView];
        [window.contentView registerForDraggedTypes:@[NSPasteboardTypeFileURL]];
        window.contentView.wantsLayer = YES;
        window.contentView.layer.contentsGravity = kCAGravityResize;
        window.delegate = delegate;
        [window center];
        if (probe) [window orderFront:nil];
        else {
            [window makeKeyAndOrderFront:nil];
            [NSApp activateIgnoringOtherApps:YES];
        }
        return 1;
    }
}

// The host draws synchronously on the main thread. Retain repeated faces
// across label autorelease pools without an unbounded cache of sizes.
static struct { double px; uint32_t face; NSFont *font; } fonts[64];
static size_t font_count;

static NSFont *studio_font(double px, uint32_t style) {
    uint32_t face = style & 99u;
    for (size_t i=0;i<font_count;i++)
        if (fonts[i].px==px && fonts[i].face==face) return fonts[i].font;
    NSFontWeight weight = (face&2) ? NSFontWeightSemibold : (face&1) ? NSFontWeightMedium : NSFontWeightRegular;
    NSFont *font = (face&32) ? [NSFont monospacedSystemFontOfSize:px weight:weight] :
        [NSFont monospacedDigitSystemFontOfSize:px weight:weight];
    if (face&64) font = [NSFont fontWithName:@"AvenirNextCondensed-Heavy" size:px] ?: font;
    if (font && font_count < sizeof(fonts)/sizeof(fonts[0])) {
        fonts[font_count].px = px;
        fonts[font_count].face = face;
        fonts[font_count++].font = font;
    }
    return font;
}

void bst_close(void) {
    @autoreleasepool {
        held = pressed = 0;
        while (font_count) fonts[--font_count].font = nil;
        invoked = nil; controls = nil; nextControls = nil; focused = nextFocused = nil;
        window.delegate = nil;
        [window close]; window = nil; input = nil;
        if (bitmap) CGContextRelease(bitmap);
        if (space) CGColorSpaceRelease(space);
        space = NULL; bitmap = NULL;
    }
}

uint64_t bst_peak(void) {
    struct rusage r;
    return getrusage(RUSAGE_SELF, &r) ? 0 : (uint64_t)r.ru_maxrss;
}

void bst_discard_movement(void) { held = pressed = 0; }

uint32_t bst_movement(void) {
    @autoreleasepool {
        if (!(held | pressed)) return 0;
        if (closed || !window.isKeyWindow || !NSApp.isActive || (NSEvent.modifierFlags & shortcuts))
            return held = pressed = 0;
        // Report fresh presses once, even if keyUp preceded this poll. Use
        // the event timestamp so a backlog cannot replay old taps.
        uint32_t taps = 0;
        for (unsigned i=0; i<6; ++i) {
            uint32_t bit = 1u<<i;
            if ((pressed & bit) && NSProcessInfo.processInfo.systemUptime-pressedAt[i] <= 0.25) taps |= bit;
        }
        pressed = 0;
        if (!(NSEvent.modifierFlags & NSEventModifierFlagShift)) held &= ~64u;
        // After a slow frame the matching keyUp can still be queued behind
        // keyDown. Let AppKit deliver it in order before moving on a stale hold.
        if (held & ~taps & 63u) {
            for (NSEvent *pending in input)
                if (pending.type == NSEventTypeKeyUp) return taps;
            if ([NSApp nextEventMatchingMask:NSEventMaskKeyUp untilDate:NSDate.distantPast
                                      inMode:NSDefaultRunLoopMode dequeue:NO]) return taps;
        }
        return held | taps;
    }
}

// Event payload is position, scroll delta/magnification, modifiers, button,
// click count, virtual key, unicode, content size and backing scale.
static uint32_t translate(NSEvent *e, double *out, NSSize size) {
    NSPoint p = [window.contentView convertPoint:e.locationInWindow fromView:nil];
    out[0] = p.x; out[1] = size.height-p.y;
    NSEventModifierFlags m = e.modifierFlags;
    out[4] = ((m & NSEventModifierFlagShift) ? 1 : 0) |
        ((m & NSEventModifierFlagCommand) ? 2 : 0) |
        ((m & NSEventModifierFlagControl) ? 4 : 0) |
        ((m & NSEventModifierFlagOption) ? 8 : 0);
    switch (e.type) {
        case NSEventTypeLeftMouseDown: case NSEventTypeRightMouseDown: case NSEventTypeOtherMouseDown:
            if (!NSPointInRect(p,window.contentView.bounds)) break;
            out[5] = e.type==NSEventTypeRightMouseDown ? 1 : e.buttonNumber; out[6] = e.clickCount; return 1;
        case NSEventTypeLeftMouseUp: case NSEventTypeRightMouseUp: case NSEventTypeOtherMouseUp:
            out[5] = e.type==NSEventTypeRightMouseUp ? 1 : e.buttonNumber; return 2;
        case NSEventTypeLeftMouseDragged: case NSEventTypeRightMouseDragged: case NSEventTypeOtherMouseDragged:
            out[5] = e.type==NSEventTypeRightMouseDragged ? 1 : e.buttonNumber; return 3;
        case NSEventTypeMouseMoved: return 4;
        case NSEventTypeScrollWheel: {
            double unit = e.hasPreciseScrollingDeltas ? 1 : 40;
            out[2] = e.scrollingDeltaX*unit; out[3] = e.scrollingDeltaY*unit; return 5;
        }
        case NSEventTypeMagnify: out[3] = e.magnification; return 6;
        case NSEventTypeFlagsChanged:
            if (m & shortcuts) held = pressed = 0;
            else if (m & NSEventModifierFlagShift) held |= 64;
            else held &= ~64u;
            break;
        case NSEventTypeKeyUp:
            for (unsigned i=0; i<6; ++i)
                if (movementCodes[i] == e.keyCode) held &= ~(1u<<i);
            break;
        case NSEventTypeKeyDown: {
            NSString *s = e.charactersIgnoringModifiers;
            if (m & shortcuts) held = pressed = 0;
            else if (window.isKeyWindow && NSApp.isActive && s.length == 1) {
                unichar letter = [s.lowercaseString characterAtIndex:0];
                for (unsigned i=0; i<6; ++i) {
                    if (letter != "wasdqe"[i]) continue;
                    // A repeat belongs to the original hold. Re-arming taps
                    // would replay motion past a keyUp queued on a slow frame.
                    if (e.isARepeat) continue;
                    movementCodes[i] = e.keyCode;
                    pressedAt[i] = e.timestamp;
                    pressed |= 1u<<i;
                    held |= (1u<<i) | ((m & NSEventModifierFlagShift) ? 64 : 0);
                }
            }
            out[7] = e.keyCode;
            out[8] = s.length ? [s characterAtIndex:0] : 0;
            return 7;
        }
        default: break;
    }
    return 0;
}

void bst_dimensions(double *out, size_t n) {
    if (!window || !out || n < 12) return;
    NSSize size = window.contentView.bounds.size;
    out[9] = size.width; out[10] = size.height; out[11] = window.backingScaleFactor;
}

uint32_t bst_next(double *out, size_t n, uint32_t wait) {
    @autoreleasepool {
        if (!window || !out || n < 12) return 9;
        memset(out,0,12*sizeof(*out));
        NSDate *until = wait ? [NSDate dateWithTimeIntervalSinceNow:wait/1000.0] : NSDate.distantPast;
        for (int i = 0; ; ++i) {
            bst_dimensions(out,n);
            if (closed) { closed=false; projectCommand=0; return 9; }
            if (projectCommand) { out[7] = projectCommand; projectCommand=0; return 10; }
            if (invoked) {
                StudioButton *button = invoked;
                invoked = nil;
                if (![controls containsObject:button]) continue;
                NSRect rect = button.accessibilityFrameInParentSpace;
                out[0] = NSMidX(rect);
                out[1] = out[10]-NSMidY(rect);
                out[6] = 1;
                return 1;
            }
            if (input.count) {
                NSEvent *event = input.firstObject;
                [input removeObjectAtIndex:0];
                uint32_t kind = translate(event,out,NSMakeSize(out[9],out[10]));
                if (kind) return kind;
                continue;
            }
            // Yield to rendering and jobs even during sustained native activity.
            if (i >= 32) return 0;
            NSEvent *e = [NSApp nextEventMatchingMask:NSEventMaskAny untilDate:until
                                               inMode:NSDefaultRunLoopMode dequeue:YES];
            if (!e) {
                if (closed || projectCommand || invoked || input.count) continue;
                bst_dimensions(out,n);
                return 0;
            }
            if (e.type == NSEventTypeKeyDown && (e.modifierFlags & shortcuts)) held = pressed = 0;
            [NSApp sendEvent:e];
            [NSApp updateWindows];
            until = NSDate.distantPast;
        }
    }
}

int32_t bst_begin(uint32_t w, uint32_t h, double ratio) {
    @autoreleasepool {
        if (!w || !h || !isfinite(ratio) || ratio <= 0) return 0;
        if (bitmap && (width!=w || height!=h)) { CGContextRelease(bitmap); bitmap = NULL; }
        width = w; height = h; scale = ratio;
        if (!bitmap) bitmap = CGBitmapContextCreate(NULL,w,h,8,4*(size_t)w,space,
            kCGBitmapByteOrder32Big | kCGImageAlphaPremultipliedLast);
        if (!bitmap) return 0;
        if (window) nextControls = [NSMutableArray arrayWithCapacity:controls.count];
        CGContextSaveGState(bitmap);
        CGContextTranslateCTM(bitmap,0,h);
        CGContextScaleCTM(bitmap,ratio,-ratio);
        saved = NSGraphicsContext.currentContext;
        NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithCGContext:bitmap flipped:YES];
        return 1;
    }
}

void bst_end(void) {
    @autoreleasepool {
        NSGraphicsContext.currentContext = saved; saved = nil;
        CGContextRestoreGState(bitmap);
        if (window) {
            BOOL changed = ![controls isEqualToArray:nextControls];
            controls = nextControls;
            nextControls = nil;
            StudioContent *canvas = (StudioContent *)window.contentView;
            NSMutableArray *fields = [NSMutableArray array];
            for (NSAccessibilityElement *element in controls) {
                if ([element.accessibilityIdentifier hasPrefix:@"entry."])
                    [fields addObject:[NSValue valueWithRect:element.accessibilityFrameInParentSpace]];
            }
            if (![canvas.numberFields isEqualToArray:fields]) {
                canvas.numberFields = fields;
                [window invalidateCursorRectsForView:canvas];
            }
            BOOL moved = focused != nextFocused;
            focused = nextFocused;
            nextFocused = nil;
            if (moved) NSAccessibilityPostNotification(focused ?: window.contentView,NSAccessibilityFocusedUIElementChangedNotification);
            if (changed) NSAccessibilityPostNotification(window.contentView,NSAccessibilityLayoutChangedNotification);
            CGImageRef image = CGBitmapContextCreateImage(bitmap);
            [CATransaction begin];
            [CATransaction setDisableActions:YES];
            window.contentView.layer.contentsScale = scale;
            window.contentView.layer.contents = (__bridge id)image;
            [CATransaction commit];
            CGImageRelease(image);
        }
    }
}

void bst_capture(uint8_t *dst, size_t n) {
    if (bitmap && n == 4*width*height) memcpy(dst,CGBitmapContextGetData(bitmap),n);
}

#define COMPONENTS(c) (((c)>>16)&255)/255., (((c)>>8)&255)/255., ((c)&255)/255., ((c)>>24)/255.
void bst_shape(uint32_t op, double x, double y, double w, double h, double r, uint32_t c) {
    CGRect b = CGRectMake(x,y,w,h);
    if (op == 3) { CGContextSaveGState(bitmap); CGContextClipToRect(bitmap,b); return; }
    if (op == 4) { CGContextRestoreGState(bitmap); return; }
    if (op == 2) {
        CGContextSetRGBStrokeColor(bitmap,COMPONENTS(c)); CGContextSetLineWidth(bitmap,r);
        CGContextMoveToPoint(bitmap,x,y); CGContextAddLineToPoint(bitmap,w,h);
        CGContextStrokePath(bitmap); return;
    }
    if (w<=0 || h<=0) return;
    CGContextSetRGBFillColor(bitmap,COMPONENTS(c));
    if (op == 1) CGContextFillEllipseInRect(bitmap,b);
    else if (r>0) {
        r = MIN(r,MIN(w,h)/2);
        CGPathRef path = CGPathCreateWithRoundedRect(b,r,r,NULL);
        CGContextAddPath(bitmap,path); CGContextFillPath(bitmap); CGPathRelease(path);
    } else CGContextFillRect(bitmap,b);
}

void bst_text(const uint8_t *p, size_t n, double x, double y, double w, double px,
              uint32_t style, uint32_t c) {
    if (w<=0 || !n) return;
    @autoreleasepool {
        NSString *s = utf8(p,n);
        NSColor *ink = [NSColor colorWithSRGBRed:((c>>16)&255)/255. green:((c>>8)&255)/255.
                                         blue:(c&255)/255. alpha:(c>>24)/255.];
        if (style & 16) {
            NSImage *icon = [NSImage imageWithSystemSymbolName:s accessibilityDescription:nil];
            if (!icon) return;
            NSImageSymbolConfiguration *config = [NSImageSymbolConfiguration configurationWithPointSize:px weight:NSFontWeightMedium];
            icon = [icon imageWithSymbolConfiguration:[config configurationByApplyingConfiguration:
                [NSImageSymbolConfiguration configurationWithPaletteColors:@[ink]]]];
            NSSize sz = icon.size;
            double k = MIN(px/MAX(1,sz.width),px/MAX(1,sz.height));
            [icon drawInRect:NSMakeRect(x+(w-k*sz.width)/2,y-k*sz.height/2,k*sz.width,k*sz.height)
                    fromRect:NSZeroRect operation:NSCompositingOperationSourceOver fraction:1 respectFlipped:YES hints:nil];
            return;
        }
        NSFont *font = studio_font(px,style);
        NSMutableParagraphStyle *para = [NSMutableParagraphStyle new];
        para.lineBreakMode = NSLineBreakByTruncatingTail;
        para.alignment = (style&4) ? NSTextAlignmentCenter : (style&8) ? NSTextAlignmentRight : NSTextAlignmentLeft;
        double h = ceil(font.ascender-font.descender+font.leading);
        [s drawInRect:NSMakeRect(x,y-h/2,w,h+2) withAttributes:@{
            NSFontAttributeName:font, NSForegroundColorAttributeName:ink, NSParagraphStyleAttributeName:para}];
    }
}

// Draw synchronously. Never retain a pointer into a Blood buffer.
static void draw_pixels(const uint8_t *p, size_t n, uint32_t sw, uint32_t sh,
                double x,double y,double w,double h, int filtered) {
    if (!sw || !sh || w<=0 || h<=0 || n/(size_t)sw/4 != sh || n%((size_t)sw*4)) return;
    CGDataProviderRef data = CGDataProviderCreateWithData(NULL,p,n,NULL);
    CGImageRef img = CGImageCreate(sw,sh,8,32,4*(size_t)sw,space,kCGBitmapByteOrder32Big |
        kCGImageAlphaLast,data,NULL,filtered!=0,kCGRenderingIntentDefault);
    CGContextSaveGState(bitmap);
    CGContextTranslateCTM(bitmap,x,y+h); CGContextScaleCTM(bitmap,1,-1);
    CGContextSetInterpolationQuality(bitmap,!filtered && w>=sw ? kCGInterpolationNone : kCGInterpolationLow);
    CGContextDrawImage(bitmap,CGRectMake(0,0,w,h),img);
    CGContextRestoreGState(bitmap);
    CGImageRelease(img); CGDataProviderRelease(data);
}
void bst_pixels(const uint8_t *p, size_t n, uint32_t sw, uint32_t sh,
                double x,double y,double w,double h) {
    draw_pixels(p,n,sw,sh,x,y,w,h,0);
}

void bst_preview(const uint32_t *p, size_t n, uint32_t sw, uint32_t sh,
                double x,double y,double w,double h) {
    if (n<=SIZE_MAX/4) draw_pixels((const uint8_t *)p,n*4,sw,sh,x,y,w,h,1);
}

void bst_raster(const uint32_t *p, size_t n, uint32_t sw, uint32_t sh,
                double x,double y,double w,double h) {
    bst_pixels((const uint8_t *)p,n*4,sw,sh,x,y,w,h);
}

// The caller validates the chosen destination and publishes without replacing.
uint64_t bst_save(uint8_t *out, size_t n, uint32_t gaussians) {
    @autoreleasepool {
        if (!window) return 0;
        held = pressed = 0;
        NSSavePanel *panel = NSSavePanel.savePanel;
        panel.delegate = delegate;
        panel.identifier = @"ExportPLY";
        panel.message = gaussians ? @"Export all Gaussians and colors without the sky layer. Choose a new file." :
            @"Export filtered landmarks. Choose a new file.";
        panel.nameFieldStringValue = gaussians ? @"gaussians.ply" : @"landmarks.ply";
        if (finish_modal([panel runModal]) != NSModalResponseOK) return 0;
        return copy_utf8(panel.URL.path,out,n,0);
    }
}

uint64_t bst_choose_splats(uint8_t *out, size_t n) {
    @autoreleasepool {
        if (!window) return 0;
        held = pressed = 0;
        NSOpenPanel *panel = NSOpenPanel.openPanel;
        panel.identifier = @"SplatModel";
        panel.title = @"Open BloodSplat model";
        panel.canChooseDirectories = NO;
        panel.allowsMultipleSelection = NO;
        if (finish_modal([panel runModal]) != NSModalResponseOK) return 0;
        return copy_utf8(panel.URL.path,out,n,0);
    }
}

uint64_t bst_choose_path(uint8_t *out, size_t n, uint32_t purpose) {
    @autoreleasepool {
        if (purpose == 3) {
            uint64_t length = copy_utf8(droppedPath,out,n,0);
            droppedPath = nil;
            return length;
        }
        if (!out || !n || !window || purpose > 4) return UINT64_MAX;
        bst_discard_movement();
        NSOpenPanel *panel = NSOpenPanel.openPanel;
        if (!panel) return UINT64_MAX;
        BOOL many = purpose == 4;
        BOOL video = purpose == 1 || many;
        panel.message = many ? @"Choose X5 recordings from one visit (.insv)" : purpose == 1 ? @"Choose X5 recording (.insv)" :
            purpose == 2 ? @"Choose a location for the new walk" : @"Open solved BloodSpatial project";
        panel.identifier = video ? @"X5Recording" : purpose == 2 ? @"WalkDestination" : @"ProjectFolder";
        panel.canChooseFiles = video;
        panel.canChooseDirectories = !video;
        panel.canCreateDirectories = purpose == 2;
        panel.allowsMultipleSelection = many;
        NSModalResponse result = finish_modal([panel runModal]);
        if (result == NSModalResponseCancel) return 0;
        if (result != NSModalResponseOK) return UINT64_MAX;
        if (many) {
            if (!panel.URLs.count) return UINT64_MAX;
            size_t used = 0;
            for (NSURL *url in panel.URLs) {
                if (!url.isFileURL) return UINT64_MAX;
                uint64_t length = copy_utf8(url.path,out+used,n-used,UINT64_MAX);
                if (length >= n-used) return UINT64_MAX;
                used += length;
                out[used++] = 0;
            }
            return used;
        }
        if (!panel.URL.isFileURL) return UINT64_MAX;
        return copy_utf8(panel.URL.path,out,n,UINT64_MAX);
    }
}

void bst_startup_error(const uint8_t *message, size_t n) {
    @autoreleasepool {
        if (!message || !n) return;
        start_app(NO);
        [NSApp activateIgnoringOtherApps:YES];
        NSAlert *alert = [NSAlert new];
        alert.messageText = @"BloodSpatial Studio";
        alert.informativeText = utf8(message,n);
        [alert runModal];
    }
}
