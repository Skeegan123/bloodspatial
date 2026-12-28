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
static NSGraphicsContext *saved;
static uint32_t held, pressed;
static CGKeyCode movementCodes[6];
static NSTimeInterval pressedAt[6];
static const NSEventModifierFlags shortcuts = NSEventModifierFlagCommand |
    NSEventModifierFlagControl | NSEventModifierFlagOption;

@interface StudioDelegate : NSObject <NSWindowDelegate>
@end
@implementation StudioDelegate
- (BOOL)windowShouldClose:(NSWindow *)sender { held = pressed = 0; closed = true; return NO; }
- (void)windowDidResignKey:(NSNotification *)note { held = pressed = 0; }
@end
static StudioDelegate *delegate;

static NSString *utf8(const uint8_t *p, size_t n) {
    return [[NSString alloc] initWithBytes:p length:n encoding:NSUTF8StringEncoding] ?: @"";
}

static void start_app(BOOL probe) {
    static BOOL launched;
    if (launched) return;
    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:probe ? NSApplicationActivationPolicyAccessory : NSApplicationActivationPolicyRegular];
    [NSApp finishLaunching];
    launched = YES;
}

int32_t bst_open(double w, double h, uint32_t mode) {
    @autoreleasepool {
        closed = false;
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
        window.title = @"BloodSpatial Studio";
        window.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
        window.contentMinSize = NSMakeSize(800,540);
        window.acceptsMouseMovedEvents = YES;
        window.contentView.wantsLayer = YES;
        window.contentView.layer.contentsGravity = kCAGravityResize;
        delegate = [StudioDelegate new];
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
    uint32_t face = style & 35u;
    for (size_t i=0;i<font_count;i++)
        if (fonts[i].px==px && fonts[i].face==face) return fonts[i].font;
    NSFontWeight weight = (face&2) ? NSFontWeightSemibold : (face&1) ? NSFontWeightMedium : NSFontWeightRegular;
    NSFont *font = (face&32) ? [NSFont monospacedSystemFontOfSize:px weight:weight] :
        [NSFont monospacedDigitSystemFontOfSize:px weight:weight];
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
        [window close]; window = nil; delegate = nil;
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
            if ((held & bit) && !CGEventSourceKeyState(kCGEventSourceStateCombinedSessionState, movementCodes[i]))
                held &= ~bit;
            if ((pressed & bit) && NSProcessInfo.processInfo.systemUptime-pressedAt[i] <= 0.25) taps |= bit;
        }
        pressed = 0;
        if (!(NSEvent.modifierFlags & NSEventModifierFlagShift)) held &= ~64u;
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
            else if (!e.isARepeat && window.isKeyWindow && NSApp.isActive && s.length == 1) {
                unichar letter = [s.lowercaseString characterAtIndex:0];
                for (unsigned i=0; i<6; ++i) {
                    if (letter != "wasdqe"[i]) continue;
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
        if (!window || n < 12) return 9;
        if (closed) { closed=false; return 9; }
        NSDate *until = [NSDate dateWithTimeIntervalSinceNow:wait/1000.0];
        for (;;) {
            bst_dimensions(out,n);
            NSEvent *e = [NSApp nextEventMatchingMask:NSEventMaskAny untilDate:until
                                               inMode:NSDefaultRunLoopMode dequeue:YES];
            if (!e) return closed ? 9 : 0;
            if (e.window == window) {
                uint32_t kind = translate(e,out,NSMakeSize(out[9],out[10]));
                if (kind) return kind;
            }
            [NSApp sendEvent:e];
            [NSApp updateWindows];
            if (closed) { closed=false; return 9; }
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
uint64_t bst_save(uint8_t *out, size_t n) {
    @autoreleasepool {
        if (!window) return 0;
        held = pressed = 0;
        NSSavePanel *panel = NSSavePanel.savePanel;
        panel.nameFieldStringValue = @"landmarks.ply";
        if ([panel runModal] != NSModalResponseOK) return 0;
        NSData *data = [panel.URL.path dataUsingEncoding:NSUTF8StringEncoding];
        if (data.length <= n) memcpy(out, data.bytes, data.length);
        return data.length;
    }
}

uint64_t bst_choose_splats(uint8_t *out, size_t n) {
    @autoreleasepool {
        if (!window) return 0;
        held = pressed = 0;
        NSOpenPanel *panel = NSOpenPanel.openPanel;
        panel.title = @"Open BloodSplat model";
        panel.canChooseDirectories = NO;
        panel.allowsMultipleSelection = NO;
        if ([panel runModal] != NSModalResponseOK) return 0;
        NSData *data = [panel.URL.path dataUsingEncoding:NSUTF8StringEncoding];
        if (data.length <= n) memcpy(out, data.bytes, data.length);
        return data.length;
    }
}

uint64_t bst_choose_path(uint8_t *out, size_t n, uint32_t purpose) {
    @autoreleasepool {
        if (!out || !n || !window || purpose > 2) return UINT64_MAX;
        bst_discard_movement();
        NSOpenPanel *panel = NSOpenPanel.openPanel;
        if (!panel) return UINT64_MAX;
        panel.message = purpose == 1 ? @"Choose X5 recording (.insv)" :
            purpose == 2 ? @"Choose a location for the new walk" : @"Open solved BloodSpatial project";
        panel.canChooseFiles = purpose == 1;
        panel.canChooseDirectories = purpose != 1;
        panel.canCreateDirectories = purpose == 2;
        panel.allowsMultipleSelection = NO;
        NSModalResponse result = [panel runModal];
        if (result == NSModalResponseCancel) return 0;
        if (result != NSModalResponseOK || !panel.URL.isFileURL) return UINT64_MAX;
        NSData *data = [panel.URL.path dataUsingEncoding:NSUTF8StringEncoding];
        if (!data.length) return UINT64_MAX;
        if (data.length <= n) memcpy(out, data.bytes, data.length);
        return data.length;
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
