// One UI thread. GDI+ draws into the same top-down bitmap for paint and --smoke.
#define UNICODE
#define _UNICODE
#include <algorithm>
#include <windows.h>
#include <windowsx.h>
#include <commdlg.h>
#include <shobjidl.h>
#include <shlobj.h>
#include <gdiplus.h>
#include <psapi.h>
#include <stdint.h>
#include <math.h>

using namespace Gdiplus;

static HWND window;
static ULONG_PTR token;
static bool closing, dragging, lost;
static const BYTE movementKeys[] = {'W', 'A', 'S', 'D', 'Q', 'E', VK_SHIFT};
static uint32_t held, pressed;
static DWORD pressedAt[_countof(movementKeys)];
static POINT last;
static BITMAPINFO info;
static BYTE *bits;
static Bitmap *bitmap;
static Graphics *pen;
static double textScale;
static GraphicsState clips[16];
static unsigned depth;

enum class LabelFace { Semibold, Primary, Alternate, Generic };
struct LabelFont {
    LabelFace face;
    bool mono;
    int weight;
    REAL em, height;
    Font *font;
};
static LabelFont fonts[32];
static unsigned nextFont;
static REAL textDpi;

static void clear_fonts() {
    for (LabelFont &entry : fonts) {
        delete entry.font;
        entry = {};
    }
    nextFont = 0;
}

static RECT frame(int w, int h, UINT dpi) {
    RECT r = {0, 0, MulDiv(w, dpi, 96), MulDiv(h, dpi, 96)};
    AdjustWindowRectExForDpi(&r, WS_OVERLAPPEDWINDOW, FALSE, 0, dpi);
    return r;
}

// Expose standard button and text controls to UI Automation. The parent
// paints their contents in one bitmap. Hit testing still belongs to the
// canvas, including wheel, drag, multi-click and pointer capture.
struct Control {
    HWND handle;
    WNDPROC native;
    Control *next;
    RECT rect;
    WCHAR *caption;
    size_t length;
    bool text, focused;
    uint8_t key[1];
};
static Control *controls, **cursor, *invoked, *requestedFocus;
static const UINT controlEvent = WM_APP+1;

static bool studioTarget(HWND handle) {
    return window && (handle == window || IsChild(window,handle));
}

// UI Automation queries the actual keyboard target. Restore it only inside
// Studio, after the new control list is complete and outside WM_SETFOCUS.
static void syncFocus() {
    HWND current = GetFocus();
    if (cursor || requestedFocus || closing || !studioTarget(current) || !IsWindowEnabled(window)) return;
    HWND target = window;
    for (Control *c = controls; c; c = c->next) {
        if (c->focused) { target = c->handle; break; }
    }
    if (target != current) SetFocus(target);
}

static LRESULT CALLBACK controlProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    Control *c = (Control *)GetWindowLongPtrW(hwnd,GWLP_USERDATA);
    switch (msg) {
    case WM_NCHITTEST: return HTTRANSPARENT;
    case WM_ERASEBKGND: return 1;
    case WM_PAINT: {
        PAINTSTRUCT paint;
        BeginPaint(hwnd,&paint);
        EndPaint(hwnd,&paint);
        return 0;
    }
    case BM_CLICK:
        if (c && !c->text && !invoked && IsWindowEnabled(window)) {
            // Do not enter a native modal dialog in an automation callback.
            // The click supersedes earlier focus, never a subsequent request.
            requestedFocus = nullptr;
            invoked = c;
            PostMessageW(window,controlEvent,0,0);
        }
        return 0;
    case WM_SETFOCUS:
        if (!c->text && (!c->focused || invoked)) {
            requestedFocus = c;
            PostMessageW(window,controlEvent,0,0);
        }
        break;
    case WM_KILLFOCUS:
        if (requestedFocus == c) requestedFocus = nullptr;
        if (!studioTarget((HWND)wp)) held = pressed = 0;
        break;
    }
    return CallWindowProcW(c->native,hwnd,msg,wp,lp);
}

static void removeControl(Control **link) {
    Control *c = *link;
    *link = c->next;
    if (invoked == c) invoked = nullptr;
    if (requestedFocus == c) requestedFocus = nullptr;
    if (GetFocus() == c->handle) SetFocus(window);
    DestroyWindow(c->handle);
    free(c->caption);
    free(c);
}

extern "C" void bst_control(const uint8_t *key, size_t k, const uint8_t *name, size_t n,
                            double x, double y, double w, double h, uint32_t flags) {
    if (!window || !cursor || !k || !n || k>SIZE_MAX-sizeof(Control) || n>INT_MAX) return;
    bool text = (flags&4) != 0;
    // A mode change can add controls before the current keyboard target.
    // Reuse its HWND by key and retire only unused controls at frame end.
    Control **link = cursor;
    while (*link && ((*link)->text != text || (*link)->length != k || memcmp((*link)->key,key,k)))
        link = &(*link)->next;
    Control *c = *link;
    if (!c) {
        c = (Control *)calloc(1,sizeof(Control)+k);
        if (!c) return;
        c->handle = CreateWindowExW(WS_EX_TRANSPARENT|WS_EX_NOPARENTNOTIFY,
            text ? L"STATIC" : L"BUTTON",L"",WS_CHILD|(text ? SS_OWNERDRAW : BS_OWNERDRAW|WS_TABSTOP),
            0,0,0,0,window,nullptr,GetModuleHandleW(nullptr),nullptr);
        if (!c->handle) {free(c);return;}
        c->text = text;
        c->length = k;
        memcpy(c->key,key,k);
        SetWindowLongPtrW(c->handle,GWLP_USERDATA,(LONG_PTR)c);
        c->native = (WNDPROC)SetWindowLongPtrW(c->handle,GWLP_WNDPROC,(LONG_PTR)controlProc);
    } else *link = c->next;
    c->next = *cursor;
    *cursor = c;
    cursor = &c->next;
    // Use the physical window DPI, even when the backing surface is capped.
    const double scale = GetDpiForWindow(window)/96.0;
    RECT bounds = {(LONG)floor(x*scale),(LONG)floor(y*scale),(LONG)ceil((x+w)*scale),(LONG)ceil((y+h)*scale)};
    if (!EqualRect(&c->rect,&bounds)) {
        c->rect = bounds;
        SetWindowPos(c->handle,nullptr,bounds.left,bounds.top,bounds.right-bounds.left,bounds.bottom-bounds.top,
            SWP_NOACTIVATE|SWP_NOZORDER|SWP_NOREDRAW|SWP_SHOWWINDOW);
    }
    WCHAR *label = (WCHAR *)calloc(n+1,sizeof(WCHAR));
    if (label && MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,(const char *)name,(int)n,label,(int)n) &&
        (!c->caption || wcscmp(c->caption,label))) {
        if (invoked == c) invoked = nullptr;
        if (requestedFocus == c) requestedFocus = nullptr;
        free(c->caption);
        c->caption = label;
        label = nullptr;
        SetWindowTextW(c->handle,c->caption);
    }
    free(label);
    c->focused = !text && (flags&2)!=0;
}

static LRESULT CALLBACK dispatch(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_SETFOCUS:
        if (controls) PostMessageW(hwnd,controlEvent,0,0);
        break;
    case controlEvent:
        syncFocus();
        return 0;
    case WM_KILLFOCUS:
        if (!studioTarget((HWND)wp)) held = pressed = 0;
        break;
    case WM_CANCELMODE: case WM_ENTERMENULOOP: case WM_ENTERSIZEMOVE:
        held = pressed = 0;
        break;
    case WM_CLOSE:
        held = pressed = 0;
        closing = true; // Blood may prompt for unsaved edits or a running job.
        return 0;
    case WM_CAPTURECHANGED:
        if (dragging) { dragging = false; lost = true; }
        return 0;
    case WM_GETMINMAXINFO: {
        RECT r = frame(800, 540, GetDpiForWindow(hwnd));
        ((MINMAXINFO *)lp)->ptMinTrackSize = {r.right-r.left, r.bottom-r.top};
        return 0;
    }
    case WM_FONTCHANGE:
        clear_fonts();
        break;
    case WM_DPICHANGED: {
        clear_fonts();
        RECT r = *(RECT *)lp;
        SetWindowPos(hwnd, nullptr, r.left, r.top, r.right-r.left, r.bottom-r.top,
                     SWP_NOZORDER | SWP_NOACTIVATE);
        return 0;
    }
    case WM_PAINT: {
        PAINTSTRUCT ps;
        HDC dc = BeginPaint(hwnd, &ps);
        if (bitmap && !pen) {
            int w = info.bmiHeader.biWidth, h = -info.bmiHeader.biHeight;
            RECT client = {};
            GetClientRect(hwnd, &client);
            // The viewport may cap the backing resolution on large displays.
            // Keep the shown image and logical pointer coordinates aligned.
            if (client.right == w && client.bottom == h)
                SetDIBitsToDevice(dc, 0, 0, w, h, 0, 0, 0, h, bits, &info, DIB_RGB_COLORS);
            else if (client.right && client.bottom)
                StretchDIBits(dc, 0, 0, client.right, client.bottom, 0, 0, w, h, bits, &info, DIB_RGB_COLORS, SRCCOPY);
        }
        EndPaint(hwnd, &ps);
        return 0;
    }
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

extern "C" {
void bst_close() {
    held = pressed = 0;
    cursor = nullptr;
    while (controls) removeControl(&controls);
    if (window) DestroyWindow(window);
    window = nullptr;
    delete pen; pen = nullptr;
    clear_fonts();
    delete bitmap; bitmap = nullptr;
    free(bits); bits = nullptr;
    if (token) GdiplusShutdown(token);
    token = 0;
}

int32_t bst_open(double w, double h, uint32_t mode) {
    if (mode) SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    GdiplusStartupInput startup;
    if (GdiplusStartup(&token, &startup, nullptr) != Ok) return 0;
    if (!mode) return 1;
    closing = dragging = lost = false;
    WNDCLASSW wc = {};
    wc.style = CS_DBLCLKS;
    wc.lpfnWndProc = dispatch;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    wc.lpszClassName = L"BloodSpatialStudio";
    if (RegisterClassW(&wc) || GetLastError() == ERROR_CLASS_ALREADY_EXISTS) {
        window = CreateWindowExW(0, wc.lpszClassName, L"BloodSpatial Studio", WS_OVERLAPPEDWINDOW,
            CW_USEDEFAULT, CW_USEDEFAULT, CW_USEDEFAULT, CW_USEDEFAULT, nullptr, nullptr, wc.hInstance, nullptr);
    }
    if (!window) { bst_close(); return 0; }
    RECT r = frame((int)w, (int)h, GetDpiForWindow(window));
    MONITORINFO m = {sizeof(m)};
    GetMonitorInfoW(MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST), &m);
    RECT a = m.rcWork;
    int width = (std::min)(r.right-r.left, a.right-a.left), height = (std::min)(r.bottom-r.top, a.bottom-a.top);
    SetWindowPos(window, nullptr, a.left+(a.right-a.left-width)/2, a.top+(a.bottom-a.top-height)/2,
                 width, height, SWP_NOZORDER | SWP_NOACTIVATE);
    if (mode == 1) ShowWindow(window, SW_SHOW);
    return 1;
}

uint64_t bst_peak() {
    PROCESS_MEMORY_COUNTERS counters;
    return GetProcessMemoryInfo(GetCurrentProcess(), &counters, sizeof(counters)) ? counters.PeakWorkingSetSize : 0;
}

// The shared event contract uses Mac virtual codes for navigation only.
static unsigned navigation(WPARAM key) {
    switch (key) {
    case VK_ESCAPE: return 53;
    case VK_RETURN: return 36;
    case VK_TAB: return 48;
    case VK_END: return 119;
    case VK_HOME: return 115;
    case VK_DELETE: return 117;
    case VK_BACK: return 51;
    case VK_LEFT: return 123;
    case VK_RIGHT: return 124;
    case VK_DOWN: return 125;
    case VK_UP: return 126;
    default: return 0;
    }
}

void bst_discard_movement() { held = pressed = 0; }

uint32_t bst_movement() {
    if (!(held | pressed)) return 0;
    if (!window || closing || GetForegroundWindow() != window || !studioTarget(GetFocus()) ||
        GetAsyncKeyState(VK_CONTROL) < 0 || GetAsyncKeyState(VK_MENU) < 0 ||
        GetAsyncKeyState(VK_LWIN) < 0 || GetAsyncKeyState(VK_RWIN) < 0) return held = pressed = 0;
    // Sample each fresh press once even if already released. Discard old taps
    // after a stall, and check physical releases independently of the queue.
    uint32_t taps = 0;
    for (unsigned i=0; i<_countof(movementKeys); ++i) {
        uint32_t bit = 1u<<i;
        if ((held & bit) && GetAsyncKeyState(movementKeys[i]) >= 0) held &= ~bit;
        if ((pressed & bit) && GetTickCount()-pressedAt[i] <= 250) taps |= bit;
    }
    pressed = 0;
    return held | taps;
}

static unsigned input(const MSG &m, double *v) {
    WPARAM flags = m.wParam;
    bool alt = GetKeyState(VK_MENU) < 0;
    if (m.message == WM_SYSKEYDOWN) held = pressed = 0;
    if (m.message == WM_KEYUP || m.message == WM_SYSKEYUP) {
        for (unsigned i=0; i<_countof(movementKeys); ++i)
            if (flags == movementKeys[i]) held &= ~(1u<<i);
    }
    if (m.message == WM_KEYDOWN) {
        BYTE keys[256] = {};
        GetKeyboardState(keys);
        v[4] = (keys[VK_SHIFT] >> 7) + 4*(keys[VK_CONTROL] >> 7) + 8*alt;
        if (alt || ((keys[VK_CONTROL] | keys[VK_LWIN] | keys[VK_RWIN]) & 128)) held = pressed = 0;
        else if (!(m.lParam & (1L<<30)) && studioTarget(GetFocus())) {
            for (unsigned i=0; i<_countof(movementKeys); ++i) {
                if (flags != movementKeys[i]) continue;
                held |= (1u<<i) | ((keys[VK_SHIFT] & 128) ? 64 : 0);
                if (flags != VK_SHIFT) {
                    pressed |= 1u<<i;
                    pressedAt[i] = m.time;
                }
            }
        }
        v[7] = navigation(flags);
        // Ctrl+Q and Ctrl+Z need letters, not control characters.
        keys[VK_CONTROL] = keys[VK_LCONTROL] = keys[VK_RCONTROL] = 0;
        WCHAR ch[8];
        if (ToUnicode((UINT)flags, (m.lParam >> 16) & 255, keys, ch, 8, 4) == 1)
            v[8] = ch[0] >= 'A' && ch[0] <= 'Z' ? ch[0]+32 : ch[0];
        return 7;
    }
    if (m.message < WM_MOUSEMOVE || m.message > WM_MOUSEHWHEEL) return 0;
    POINT p = {GET_X_LPARAM(m.lParam), GET_Y_LPARAM(m.lParam)};
    v[4] = !!(flags & MK_SHIFT) + 4*!!(flags & MK_CONTROL) + 8*alt;
    unsigned kind;
    switch (m.message) {
    case WM_MOUSEWHEEL: case WM_MOUSEHWHEEL:
        ScreenToClient(window, &p);
        if (m.message == WM_MOUSEWHEEL) v[3] = 40.0*GET_WHEEL_DELTA_WPARAM(flags)/WHEEL_DELTA;
        else v[2] = -40.0*GET_WHEEL_DELTA_WPARAM(flags)/WHEEL_DELTA;
        kind = 5;
        if (m.message == WM_MOUSEWHEEL && (flags & MK_CONTROL)) {
            kind = 6;
            v[3] *= 0.003;
        }
        break;
    case WM_MOUSEMOVE:
        kind = dragging ? 3 : 4;
        last = p;
        break;
    case WM_LBUTTONDOWN: case WM_RBUTTONDOWN: case WM_MBUTTONDOWN:
    case WM_LBUTTONDBLCLK: case WM_RBUTTONDBLCLK: case WM_MBUTTONDBLCLK:
    case WM_LBUTTONUP: case WM_RBUTTONUP: case WM_MBUTTONUP: {
        // Win32 assigns consecutive down/up/double-click triples for L, R, M.
        unsigned button = m.message - WM_LBUTTONDOWN;
        v[5] = button/3;
        kind = button%3 == 1 ? 2 : 1;
        if (kind == 1) {
            v[6] = button%3 == 2 ? 2 : 1;
            SetCapture(window);
            dragging = true;
            last = p;
        } else {
            dragging = false;
            if (GetCapture() == window) ReleaseCapture();
        }
        break;
    }
    default: return 0;
    }
    double scale = GetDpiForWindow(window)/96.0;
    v[0] = p.x/scale; v[1] = p.y/scale;
    return kind;
}

void bst_dimensions(double *out, size_t n) {
    if (!window || !out || n < 12) return;
    RECT r;
    GetClientRect(window, &r);
    double scale = GetDpiForWindow(window)/96.0;
    // Blood truncates logical size * scale to allocate the physical surface.
    out[9] = r.right/scale; out[10] = r.bottom/scale; out[11] = scale;
    if (out[9]*scale < r.right) out[9] = nextafter(out[9], INFINITY);
    if (out[10]*scale < r.bottom) out[10] = nextafter(out[10], INFINITY);
}

uint32_t bst_next(double *out, size_t n, uint32_t wait) {
    if (!window || !out || n < 12) return 9;
    memset(out, 0, 12*sizeof(double));
    if (wait && !closing && !lost && !invoked && !requestedFocus)
        MsgWaitForMultipleObjectsEx(0, nullptr, wait, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
    unsigned kind = 0;
    MSG m;
    for (int i=0; i<32 && !closing && !lost && !invoked && !requestedFocus && PeekMessageW(&m, nullptr, 0, 0, PM_REMOVE); ++i) {
        if (m.message == WM_QUIT) { closing = true; break; }
        // Keyboard and wheel messages follow focus. Client mouse coordinates
        // belong to the canvas alone, so never reinterpret a child click.
        bool routed = (m.message >= WM_KEYFIRST && m.message <= WM_KEYLAST) ||
                      m.message == WM_MOUSEWHEEL || m.message == WM_MOUSEHWHEEL;
        if ((m.hwnd == window || (routed && IsChild(window,m.hwnd))) && (kind = input(m, out))) break;
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    bst_dimensions(out,n);
    if (closing) { held = pressed = 0; closing = false; return 9; }
    if (lost) {
        lost = false;
        out[0] = last.x/out[11]; out[1] = last.y/out[11];
        return 2;
    }
    if (!kind && (invoked || requestedFocus)) {
        bool click = invoked != nullptr;
        RECT r = (click ? invoked : requestedFocus)->rect;
        if (click) invoked = nullptr;
        else requestedFocus = nullptr;
        out[0] = (r.left+r.right)/(2*out[11]);
        out[1] = (r.top+r.bottom)/(2*out[11]);
        out[6] = click ? 1 : 0;
        return click ? 1 : 11;
    }
    return kind;
}

int32_t bst_begin(uint32_t w, uint32_t h, double scale) {
    if (!token || pen || !w || !h || w>INT_MAX/4 || h>INT_MAX || w>SIZE_MAX/4/h ||
        !isfinite(scale) || scale<=0) return 0;
    BITMAPINFOHEADER &b = info.bmiHeader;
    if (!bitmap || (int)w != b.biWidth || -(int)h != b.biHeight) {
        clear_fonts();
        delete bitmap; bitmap = nullptr;
        free(bits);
        bits = (BYTE *)calloc((size_t)w*h, 4);
        if (!bits) return 0;
        b.biSize = sizeof(b); b.biPlanes = 1; b.biBitCount = 32;
        b.biWidth = w; b.biHeight = -(int)h; b.biCompression = BI_RGB;
        bitmap = new Bitmap(w, h, 4*w, PixelFormat32bppPARGB, bits);
        if (!bitmap || bitmap->GetLastStatus() != Ok) { delete bitmap; bitmap = nullptr; return 0; }
    }
    pen = new Graphics(bitmap);
    if (!pen || pen->GetLastStatus() != Ok) { delete pen; pen = nullptr; return 0; }
    pen->SetPageUnit(UnitPixel);
    pen->ScaleTransform((REAL)scale, (REAL)scale);
    pen->SetPixelOffsetMode(PixelOffsetModeHalf);
    pen->SetSmoothingMode(SmoothingModeAntiAlias);
    // Grayscale hinting also works for captures and stretched backing images.
    pen->SetTextRenderingHint(TextRenderingHintAntiAliasGridFit);
    // Each frame has a fresh Graphics. Labels use pixel units and an identity transform.
    REAL dpi = pen->GetDpiY();
    if (textScale != scale || textDpi != dpi || !(dpi>0)) clear_fonts();
    textDpi = dpi;
    textScale = scale;
    cursor = &controls;
    depth = 0;
    return 1;
}

void bst_end() {
    while (cursor && *cursor) removeControl(cursor);
    cursor = nullptr;
    delete pen; pen = nullptr;
    if (window) {
        syncFocus();
        InvalidateRect(window, nullptr, FALSE);
        UpdateWindow(window);
    }
}

// The little-endian Blood raster and decoded photos both use RGBA bytes.
static void swap_rb(BYTE *dst, const BYTE *src, size_t n) {
    for (size_t i=0; i<n; i+=4) {
        dst[i] = src[i+2]; dst[i+1] = src[i+1]; dst[i+2] = src[i]; dst[i+3] = src[i+3];
    }
}

void bst_capture(uint8_t *out, size_t n) {
    if (out && bitmap && !pen && n == (size_t)info.bmiHeader.biWidth*(-info.bmiHeader.biHeight)*4)
        swap_rb(out, bits, n);
}

void bst_shape(uint32_t op, double x, double y, double w, double h, double r, uint32_t c) {
    RectF rect((REAL)x, (REAL)y, (REAL)w, (REAL)h);
    if (op == 3) {
        if (depth < _countof(clips)) {
            clips[depth] = pen->Save();
            pen->SetClip(rect, CombineModeIntersect);
        }
        ++depth;
        return;
    }
    if (op == 4) {
        if (depth && --depth < _countof(clips)) pen->Restore(clips[depth]);
        return;
    }
    if (op == 2) {
        Pen stroke(Color(c), (REAL)r);
        stroke.SetLineCap(LineCapRound, LineCapRound, DashCapRound);
        pen->DrawLine(&stroke, (REAL)x, (REAL)y, (REAL)w, (REAL)h);
        return;
    }
    if (w<=0 || h<=0) return;
    SolidBrush brush{Color(c)};
    if (op == 1) pen->FillEllipse(&brush, rect);
    else if (r<=0) pen->FillRectangle(&brush, rect);
    else {
        REAL d = (REAL)(std::min)(2*r, (std::min)(w,h));
        GraphicsPath path;
        path.AddArc(rect.X, rect.Y, d, d, 180, 90);
        path.AddArc(rect.GetRight()-d, rect.Y, d, d, 270, 90);
        path.AddArc(rect.GetRight()-d, rect.GetBottom()-d, d, d, 0, 90);
        path.AddArc(rect.X, rect.GetBottom()-d, d, d, 90, 90);
        path.CloseFigure();
        pen->FillPath(&brush, &path);
    }
}

static const LabelFont *label_font(LabelFace face, bool mono, int weight, REAL em) {
    for (const LabelFont &entry : fonts) {
        if (entry.em == em && entry.face == face && entry.mono == mono && entry.weight == weight)
            return entry.font ? &entry : nullptr;
    }

    // Font(name, ...) can silently substitute a regular generic sans face.
    bool missing = false;
    auto create = [&](const FontFamily *family) -> Font * {
        if (!family) return nullptr;
        if (family->IsAvailable() && family->IsStyleAvailable(weight))
            return new Font(family, em, weight, UnitPixel);
        Status status = family->GetLastStatus();
        missing = status == Ok || status == FontFamilyNotFound || status == FontStyleNotFound;
        return nullptr;
    };
    Font *font;
    if (face == LabelFace::Generic) {
        font = create(mono ? FontFamily::GenericMonospace() : FontFamily::GenericSansSerif());
    } else {
        const WCHAR *name = mono ? L"Consolas" : L"Segoe UI";
        if (face == LabelFace::Semibold) name = L"Segoe UI Semibold";
        if (face == LabelFace::Alternate) name = mono ? L"Liberation Mono" : L"Liberation Sans";
        FontFamily family(name);
        font = create(&family);
    }
    if (!font && !missing) return nullptr;
    REAL height = 0;
    if (font) {
        REAL line = font->IsAvailable() ? font->GetHeight(pen) : 0;
        if (font->GetLastStatus()!=Ok || !(line>0)) { delete font; return nullptr; }
        height = ceilf(line)+2;
    }
    // Remember absent families too, especially on Wine, but retry transient errors.
    LabelFont &entry = fonts[nextFont];
    nextFont = (nextFont+1)%_countof(fonts);
    delete entry.font;
    entry = {face, mono, weight, em, height, font};
    return font ? &entry : nullptr;
}

static void draw_label(const WCHAR *s, int count, double x, double y, double w, double px, uint32_t style, uint32_t c) {
    REAL left = (REAL)round(x*textScale), width = (REAL)round((x+w)*textScale)-left;
    REAL em = (REAL)round(px*textScale);
    if (width<=0 || em<=0) return;
    // Keep small captions legible at 96 DPI without enlarging a reduced backing.
    if (textScale>=1 && em<12) em = 12;

    StringFormat fmt(StringFormatFlagsNoWrap);
    fmt.SetTrimming(StringTrimmingEllipsisCharacter);
    fmt.SetAlignment(style&4 ? StringAlignmentCenter : style&8 ? StringAlignmentFar : StringAlignmentNear);
    fmt.SetLineAlignment(StringAlignmentCenter);
    SolidBrush brush{Color(c)};
    bool mono = style&32, emphasized = style&3;
    auto draw = [&](LabelFace face, int weight) {
        const LabelFont *entry = label_font(face, mono, weight, em);
        if (!entry) return false;
        RectF box(left, (REAL)round(y*textScale-entry->height/2), width, entry->height);
        return pen->DrawString(s, count, entry->font, box, &fmt, &brush) == Ok;
    };

    // Static Segoe UI has no Medium. Use the Semibold face for both weights.
    if (emphasized && !mono && draw(LabelFace::Semibold, FontStyleRegular)) return;
    int weight = emphasized ? FontStyleBold : FontStyleRegular;
    if (draw(LabelFace::Primary, weight)) return;
    // Wine's generic Tahoma Bold can widen spacing without thickening strokes.
    if (draw(LabelFace::Alternate, weight) || draw(LabelFace::Generic, weight) || !emphasized) return;
    if (draw(LabelFace::Primary, FontStyleRegular) || draw(LabelFace::Alternate, FontStyleRegular)) return;
    draw(LabelFace::Generic, FontStyleRegular);
}

void bst_text(const uint8_t *p, size_t n, double x, double y, double w, double px, uint32_t style, uint32_t c) {
    if (!p || !n || n>INT_MAX || w<=0 || px<=0) return;
    WCHAR *s = (WCHAR *)malloc(n*sizeof(WCHAR));
    if (!s) return;
    int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)p, (int)n, s, (int)n);
    if (count) {
        // Hint at the actual backing resolution, including fractional or capped scales.
        GraphicsState saved = pen->Save();
        pen->ResetTransform();
        pen->SetPixelOffsetMode(PixelOffsetModeNone);
        draw_label(s, count, x, y, w, px, style, c);
        pen->Restore(saved);
    }
    free(s);
}

struct PreviewSample {
    uint32_t lo, hi, weight;
};

// Map destination pixel centers to source pixel centers. TileFlipXY repeats
// the outer texel at each edge of the bilinear footprint.
static PreviewSample preview_sample(uint32_t i, uint32_t src, uint32_t dst) {
    double u = (std::min)(src-1.0, (std::max)(0.0, (i+0.5)*src/dst-0.5));
    uint32_t lo = (uint32_t)u;
    return {lo, (std::min)(lo+1, src-1), (uint32_t)((u-lo)*4096+0.5)};
}

static uint32_t mix_preview(uint32_t a, uint32_t b, uint32_t f) {
    return a*(4096-f) + b*f;
}

static bool copy_preview(const BYTE *p, uint32_t sw, uint32_t sh,
                         double left, double top, double w, double h) {
    const BITMAPINFOHEADER &b = info.bmiHeader;
    if (!(left>=0 && top>=0 && w>=sw && h>=sh && left+w<=b.biWidth && top+h<=-b.biHeight) ||
        left!=floor(left) || top!=floor(top) || w!=floor(w) || h!=floor(h)) return false;
    uint32_t dw = (uint32_t)w, dh = (uint32_t)h;
    // Direct writes to the premultiplied bitmap require opaque pixels.
    const uint32_t *rgba = (const uint32_t *)p;
    uint32_t opaque = UINT32_MAX;
    for (size_t i=0; i<(size_t)sw*sh; ++i) opaque &= rgba[i];
    if (opaque < 0xff000000u) return false;
    pen->Flush(FlushIntentionSync);
    if (pen->GetLastStatus()!=Ok) return false;
    size_t stride = (size_t)b.biWidth*4, rowBytes = (size_t)sw*4;
    BYTE *dst = bits+(size_t)top*stride+(size_t)left*4;
    if (dw==sw && dh==sh) {
        for (size_t row=0; row<sh; ++row)
            swap_rb(dst+row*stride, p+row*rowBytes, rowBytes);
        return true;
    }
    // Since sw <= dw, one unrounded row and the horizontal weights fit
    // in at most sizeof(PreviewSample) + 4*sizeof(uint32_t) bytes per column.
    if (SIZE_MAX/dw < sizeof(PreviewSample)+4*sizeof(uint32_t)) return false;
    auto *xs = (PreviewSample *)malloc(dw*sizeof(PreviewSample)+rowBytes*sizeof(uint32_t));
    if (!xs) return false;
    auto *row = (uint32_t *)(xs+dw);
    for (uint32_t x=0; x<dw; ++x) xs[x] = preview_sample(x, sw, dw);
    for (uint32_t y=0; y<dh; ++y) {
        PreviewSample v = preview_sample(y, sh, dh);
        const BYTE *above = p+v.lo*rowBytes, *below = p+v.hi*rowBytes;
        for (size_t k=0; k<rowBytes; ++k) row[k] = mix_preview(above[k], below[k], v.weight);
        BYTE *out = dst+y*stride;
        for (uint32_t x=0; x<dw; ++x, out+=4) {
            PreviewSample u = xs[x];
            // Two 12-bit weights leave eight bits for color. Round once.
            for (unsigned c=0; c<3; ++c)
                out[2-c] = (BYTE)((mix_preview(row[4*u.lo+c], row[4*u.hi+c], u.weight)+(1u<<23))>>24);
            out[3] = 255;
        }
    }
    free(xs);
    return true;
}

static void draw_pixels(const uint8_t *p, size_t n, uint32_t sw, uint32_t sh, double x, double y, double w, double h, bool preview) {
    if (!pen || !p || !sw || !sh || sw>INT_MAX/4 || sh>INT_MAX || sw>SIZE_MAX/4/sh ||
        n!=(size_t)sw*sh*4 || w<=0 || h<=0) return;
    if (preview && !depth && copy_preview(p, sw, sh, x*textScale, y*textScale, w*textScale, h*textScale)) return;
    BYTE *data = (BYTE *)malloc(n);
    if (!data) return;
    swap_rb(data, p, n);
    {
        Bitmap src(sw, sh, 4*sw, PixelFormat32bppARGB, data);
        pen->SetInterpolationMode(!preview && w>=sw ? InterpolationModeNearestNeighbor : InterpolationModeBilinear);
        // Extend the last pixel instead of blending a transparent border.
        ImageAttributes edge;
        if (preview) edge.SetWrapMode(WrapModeTileFlipXY);
        pen->DrawImage(&src, RectF((REAL)x, (REAL)y, (REAL)w, (REAL)h), 0, 0, (REAL)sw, (REAL)sh, UnitPixel, preview ? &edge : nullptr);
    }
    free(data);
}

void bst_pixels(const uint8_t *p, size_t n, uint32_t sw, uint32_t sh, double x, double y, double w, double h) {
    draw_pixels(p,n,sw,sh,x,y,w,h,false);
}

void bst_preview(const uint32_t *p, size_t n, uint32_t sw, uint32_t sh, double x, double y, double w, double h) {
    if (n<=SIZE_MAX/4) draw_pixels((const uint8_t *)p,n*4,sw,sh,x,y,w,h,true);
}

void bst_raster(const uint32_t *p, size_t n, uint32_t sw, uint32_t sh, double x, double y, double w, double h) {
    if (n<=SIZE_MAX/4) bst_pixels((const uint8_t *)p, n*4, sw, sh, x, y, w, h);
}

static uint64_t copy_path(const WCHAR *path, uint8_t *out, size_t n) {
    if (!path || !*path) return 0;
    int len = (int)wcslen(path);
    int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, path, len, nullptr, 0, nullptr, nullptr);
    if (size && out && (size_t)size<=n)
        return WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, path, len, (char *)out, size, nullptr, nullptr);
    return size;
}

uint32_t bst_system_icons() { return 0; }

uint32_t bst_share(const uint8_t *bytes, size_t n, uint32_t reveal) {
    if (!window || !n || n>INT_MAX) return 0;
    HGLOBAL data = GlobalAlloc(GMEM_MOVEABLE|GMEM_ZEROINIT,(n+1)*sizeof(WCHAR));
    if (!data) return 0;
    WCHAR *text = (WCHAR *)GlobalLock(data);
    bool valid = text && MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,(const char *)bytes,(int)n,text,(int)n);
    bool ok = false;
    if (valid && reveal) {
        for (WCHAR *p = text; *p; ++p) if (*p == L'/') *p = L'\\';
        HRESULT init = CoInitializeEx(nullptr,COINIT_APARTMENTTHREADED);
        PIDLIST_ABSOLUTE item = nullptr;
        if (SUCCEEDED(SHParseDisplayName(text,nullptr,&item,0,nullptr))) {
            ok = SUCCEEDED(SHOpenFolderAndSelectItems(item,0,nullptr,0));
            CoTaskMemFree(item);
        }
        if (SUCCEEDED(init)) CoUninitialize();
    }
    if (text) GlobalUnlock(data);
    if (valid && !reveal && OpenClipboard(window)) {
        if (EmptyClipboard() && SetClipboardData(CF_UNICODETEXT,data)) {
            data = nullptr;
            ok = true;
        }
        CloseClipboard();
    }
    if (data) GlobalFree(data);
    return ok;
}

void bst_title(const uint8_t *text, size_t n) {
    if (!window) return;
    WCHAR title[1024] = {};
    if (n && n < 1000 && MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)text, (int)n, title, 1000))
        wcscat_s(title, L" — ");
    wcscat_s(title,L"BloodSpatial Studio");
    SetWindowTextW(window,title);
}

static INT_PTR CALLBACK project_dialog(HWND dlg, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_INITDIALOG) {
        SetWindowLongPtrW(dlg,DWLP_USER,lp);
        SetWindowTextW(dlg,L"Project name");
        RECT rect = {0,0,210,54};
        MapDialogRect(dlg,&rect);
        int unit = rect.bottom / 9, edge = rect.right - unit;
        HWND edit = CreateWindowExW(WS_EX_CLIENTEDGE,L"EDIT",(WCHAR *)lp,
            WS_CHILD|WS_VISIBLE|WS_TABSTOP|ES_AUTOHSCROLL,unit,unit,edge-unit,3*unit,dlg,(HMENU)100,NULL,NULL);
        SendMessageW(edit,EM_SETLIMITTEXT,512,0);
        SendMessageW(edit,EM_SETSEL,0,-1);
        CreateWindowW(L"BUTTON",L"Save",WS_CHILD|WS_VISIBLE|WS_TABSTOP|BS_DEFPUSHBUTTON,
                      edge-17*unit,5*unit,8*unit,3*unit,dlg,(HMENU)IDOK,NULL,NULL);
        CreateWindowW(L"BUTTON",L"Cancel",WS_CHILD|WS_VISIBLE|WS_TABSTOP,
                      edge-8*unit,5*unit,8*unit,3*unit,dlg,(HMENU)IDCANCEL,NULL,NULL);
        const int ids[] = {100,IDOK,IDCANCEL};
        for (int id : ids)
            SendDlgItemMessageW(dlg,id,WM_SETFONT,(WPARAM)GetStockObject(DEFAULT_GUI_FONT),TRUE);
        SetFocus(edit);
        return FALSE;
    }
    if (msg != WM_COMMAND || (LOWORD(wp)!=IDOK && LOWORD(wp)!=IDCANCEL)) return FALSE;
    if (LOWORD(wp)==IDOK) GetDlgItemTextW(dlg,100,(WCHAR *)GetWindowLongPtrW(dlg,DWLP_USER),513);
    EndDialog(dlg,LOWORD(wp));
    return TRUE;
}

uint64_t bst_rename(const uint8_t *name, size_t len, uint8_t *out, size_t n) {
    if (!window) return 0;
    held = pressed = 0;
    WCHAR text[513] = {};
    if (len && len <= 512) MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,(const char *)name,(int)len,text,512);
    struct { DLGTEMPLATE d; WORD menu, windowClass, title; } dialog = {};
    dialog.d.style = WS_CAPTION | WS_SYSMENU | WS_POPUP | DS_MODALFRAME | DS_CENTER;
    dialog.d.cx = 210; dialog.d.cy = 54;
    if (DialogBoxIndirectParamW(NULL,&dialog.d,window,project_dialog,(LPARAM)text) != IDOK) return 0;
    return *text ? copy_path(text,out,n) : UINT64_MAX;
}

static uint64_t choose(uint8_t *out, size_t n, bool save, bool gaussians = false) {
    if (!window) return 0;
    held = pressed = 0;
    WCHAR path[32768] = {};
    if (save) wcscpy_s(path, gaussians ? L"gaussians.ply" : L"landmarks.ply");
    OPENFILENAMEW dialog = {sizeof(dialog)};
    dialog.hwndOwner = window;
    dialog.lpstrFile = path;
    dialog.nMaxFile = _countof(path);
    dialog.lpstrFilter = save
        ? L"PLY files (*.ply)\0*.ply\0All files\0*.*\0"
        : L"BloodSplat models (*.ply, *.bspc)\0*.ply;*.bspc\0All files\0*.*\0";
    dialog.lpstrDefExt = L"ply";
    dialog.lpstrTitle = save ? (gaussians ? L"Export Gaussian splats to a new PLY" : L"Export landmarks to a new PLY") : L"Open splats";
    dialog.Flags = OFN_NOCHANGEDIR | OFN_DONTADDTORECENT | OFN_PATHMUSTEXIST | OFN_EXPLORER |
                   OFN_HIDEREADONLY;
    if (!save) dialog.Flags |= OFN_FILEMUSTEXIST;
    if (!(save ? GetSaveFileNameW(&dialog) : GetOpenFileNameW(&dialog))) return 0;
    return copy_path(path,out,n);
}

uint64_t bst_save(uint8_t *out, size_t n, uint32_t gaussians) { return choose(out, n, true, gaussians != 0); }
uint64_t bst_choose_splats(uint8_t *out, size_t n) { return choose(out, n, false); }

static uint64_t pick_path(IFileOpenDialog *dialog, uint8_t *out, size_t n, uint32_t purpose) {
    // The shell otherwise shares a last folder by executable. Assign a
    // stable identity before configuring project, recording and destination
    // dialogs. A shell without this optional preference can still open files.
    static const GUID locations[] = {
        {0x7e4a02b1,0x16f2,0x4020,{0xa0,0x16,0x6c,0x01,0x3e,0xbb,0x82,0xa7}},
        {0xd32968f5,0x1869,0x4f32,{0xa3,0x84,0xde,0xd8,0xb8,0x6e,0x9b,0x0a}},
        {0x06e85386,0xa5f4,0x41a8,{0xbb,0x98,0x6e,0x04,0x9e,0x11,0xd1,0x57}},
    };
    const bool many = purpose == 4;
    const bool video = purpose == 1 || many;
    dialog->SetClientGuid(locations[many ? 1 : purpose]);
    const COMDLG_FILTERSPEC videoFilter = {L"Insta360 X5 recording", L"*.insv"};
    if (video && FAILED(dialog->SetFileTypes(1, &videoFilter))) return UINT64_MAX;
    const WCHAR *title = many ? L"Choose recordings from one visit" : purpose == 1 ? L"Choose X5 recording" :
        purpose == 2 ? L"Choose a location for the new walk" : L"Open solved BloodSpatial project";
    FILEOPENDIALOGOPTIONS options;
    if (FAILED(dialog->GetOptions(&options)) ||
        FAILED(dialog->SetOptions(options | (many ? FOS_ALLOWMULTISELECT : 0) | (video ? FOS_FILEMUSTEXIST : FOS_PICKFOLDERS) | FOS_FORCEFILESYSTEM |
                                  FOS_PATHMUSTEXIST | FOS_NOCHANGEDIR | FOS_DONTADDTORECENT)) ||
        FAILED(dialog->SetTitle(title))) return UINT64_MAX;
    HRESULT result = dialog->Show(window);
    if (result == HRESULT_FROM_WIN32(ERROR_CANCELLED)) return 0;
    if (many) {
        if (FAILED(result)) return UINT64_MAX;
        IShellItemArray *items = nullptr;
        if (FAILED(dialog->GetResults(&items)) || !items) return UINT64_MAX;
        DWORD count = 0;
        uint64_t used = 0;
        if (FAILED(items->GetCount(&count)) || !count) used = UINT64_MAX;
        for (DWORD i = 0; i < count && used < n; ++i) {
            IShellItem *item = nullptr;
            PWSTR path = nullptr;
            if (SUCCEEDED(items->GetItemAt(i,&item)) && item) {
                if (FAILED(item->GetDisplayName(SIGDN_FILESYSPATH,&path))) path = nullptr;
                item->Release();
            }
            uint64_t bytes = copy_path(path,out+used,n-used);
            CoTaskMemFree(path);
            if (!bytes || bytes >= n-used) { used = UINT64_MAX; break; }
            used += bytes;
            out[used++] = 0;
            if (used == n && i+1 < count) used = UINT64_MAX;
        }
        items->Release();
        return used;
    }
    IShellItem *item = nullptr;
    if (FAILED(result) || FAILED(dialog->GetResult(&item)) || !item) return UINT64_MAX;
    PWSTR path = nullptr;
    result = item->GetDisplayName(SIGDN_FILESYSPATH, &path);
    item->Release();
    uint64_t size = SUCCEEDED(result) ? copy_path(path,out,n) : 0;
    CoTaskMemFree(path);
    return size ? size : UINT64_MAX;
}

uint64_t bst_choose_path(uint8_t *out, size_t n, uint32_t purpose) {
    if (!out || !n || !window || (purpose > 2 && purpose != 4)) return UINT64_MAX;
    bst_discard_movement();
    if (FAILED(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE))) return UINT64_MAX;
    IFileOpenDialog *dialog = nullptr;
    uint64_t size = UINT64_MAX;
    if (SUCCEEDED(CoCreateInstance(__uuidof(FileOpenDialog), nullptr, CLSCTX_INPROC_SERVER,
                                   IID_PPV_ARGS(&dialog))) && dialog) {
        size = pick_path(dialog,out,n,purpose);
        dialog->Release();
    }
    CoUninitialize();
    return size;
}

void bst_startup_error(const uint8_t *message, size_t n) {
    if (!message || !n || n>INT_MAX) return;
    WCHAR *text = (WCHAR *)malloc((n+1)*sizeof(WCHAR));
    int count = text ? MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)message, (int)n, text, (int)n) : 0;
    if (count) text[count] = 0;
    MessageBoxW(nullptr, count ? text : L"Choose a solved project folder containing project.json.",
                L"BloodSpatial Studio", MB_OK | MB_ICONERROR | MB_SETFOREGROUND);
    free(text);
}
}
