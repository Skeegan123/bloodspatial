// Standalone hidden-window test from a developer prompt in this directory.
// clang++ -std=c++17 windows_tests.cpp -o input.exe -lgdi32 -luser32 -lgdiplus -lcomdlg32 -lole32 -lshell32 -lpsapi
#include <assert.h>
#include "windows.cpp"

static void draw_controls(const char *label, unsigned focus = 1, bool expanded = false) {
    assert(bst_begin(800,540,1.0));
    if (label) {
        bst_control((const uint8_t *)"recording",9,(const uint8_t *)label,strlen(label),18,100,112,36,focus == 1 ? 2 : 0);
        if (expanded) bst_control((const uint8_t *)"fps",3,(const uint8_t *)"2 fps",5,180,100,112,36,0);
        bst_control((const uint8_t *)"fine",4,(const uint8_t *)"Fine",4,expanded ? 300 : 180,100,112,36,focus == 2 ? 2 : 0);
        bst_control((const uint8_t *)"status",6,(const uint8_t *)"Job completed",13,0,0,800,1,4);
    }
    bst_end();
}

int main() {
    assert(bst_open(800,540,2) == 1 && window);
    SetFocus(window);
    assert(GetFocus() == window);
    draw_controls("New walk");
    Control *c = controls;
    assert(c && c->next && c->next->next);
    Control *other = c->next, *status = other->next;
    assert(c->focused && !c->text && !other->text && status->text && !status->next);
    WCHAR value[128];
    assert(GetClassNameW(c->handle,value,128) > 0 && !_wcsicmp(value,L"Button"));
    assert(GetWindowTextW(c->handle,value,128) > 0 && !wcscmp(value,L"New walk"));
    assert(GetClassNameW(status->handle,value,128) > 0 && !_wcsicmp(value,L"Static"));
    assert(GetWindowTextW(status->handle,value,128) > 0 && !wcscmp(value,L"Job completed"));

    // Tab must change the real keyboard target seen by UI Automation.
    // The focused button still sends keys and wheel input to Studio.
    assert(GetFocus() == c->handle && (GetWindowLongPtrW(c->handle,GWL_STYLE) & WS_TABSTOP));
    double event[12];
    const unsigned keys[] = {VK_TAB,VK_RETURN,VK_SPACE,VK_ESCAPE,'W'};
    for (unsigned key : keys) {
        assert(PostMessageW(c->handle,WM_KEYDOWN,key,1));
        assert(bst_next(event,12,0) == 7 && event[7] == navigation(key));
        assert(!invoked);
    }
    assert(held & 1);
    draw_controls("New walk",2);
    assert(GetFocus() == other->handle && (held & 1));
    draw_controls("New walk",0);
    assert(GetFocus() == window && (held & 1));
    draw_controls("New walk");
    assert(GetFocus() == c->handle && (held & 1));
    assert(PostMessageW(c->handle,WM_KEYUP,'W',1));
    assert(PostMessageW(c->handle,WM_MOUSEWHEEL,MAKEWPARAM(0,WHEEL_DELTA),0));
    assert(bst_next(event,12,0) == 5 && event[3] == 40 && !(held & 1));
    draw_controls("New walk",0);
    assert(GetFocus() == window);

    // An assistive client can set focus independently of invoking a button.
    SetFocus(c->handle);
    assert(GetFocus() == c->handle);
    assert(bst_next(event,12,0) == 11 && fabs(event[0]-74)<1 && fabs(event[1]-118)<1);
    draw_controls("New walk");
    assert(bst_next(event,12,0) == 0);
    SetFocus(nullptr);
    draw_controls("New walk");
    assert(!GetFocus());
    SetFocus(window);
    assert(bst_next(event,12,0) == 0 && GetFocus() == c->handle);

    // Real pointer events go to the renderer. An accessibility invocation
    // synthesizes exactly one click at the center of the corresponding zone.
    assert(SendMessageW(c->handle,WM_NCHITTEST,0,0) == HTTRANSPARENT);
    SendMessageW(status->handle,BM_CLICK,0,0);
    assert(!invoked);
    SendMessageW(c->handle,BM_CLICK,0,0);
    assert(invoked == c);
    SetFocus(other->handle);
    assert(bst_next(event,12,0) == 1 && fabs(event[0]-74)<1 && fabs(event[1]-118)<1 && event[6]==1);
    // A click can insert frame rates before the requested quality control.
    // Keep the same native button and deliver its new center.
    HWND fine = other->handle;
    draw_controls("New walk",0,true);
    assert(!invoked && GetFocus() == fine);
    assert(bst_next(event,12,0) == 11 && fabs(event[0]-356)<1);
    draw_controls("New walk",2);
    assert(GetFocus() == fine && controls->next->handle == fine);

    // No pending action or focus request survives a relabel or removal.
    SetFocus(c->handle);
    assert(requestedFocus == c);
    SendMessageW(c->handle,BM_CLICK,0,0);
    assert(invoked && !requestedFocus);
    draw_controls("Cancel",0);
    assert(!invoked && !requestedFocus && GetFocus() == window);
    assert(GetWindowTextW(controls->handle,value,128) > 0 && !wcscmp(value,L"Cancel"));
    SendMessageW(controls->handle,BM_CLICK,0,0);
    SetFocus(controls->handle);
    assert(invoked && requestedFocus);
    draw_controls(nullptr);
    assert(!controls && !invoked && !requestedFocus && GetFocus() == window);

    assert(navigation(VK_TAB)==48 && navigation(VK_ESCAPE)==53 && navigation(VK_RETURN)==36);
    held=3;
    pressed=1;
    SendMessageW(window,WM_KILLFOCUS,0,0);
    assert(!held && !pressed);
    SendMessageW(window,WM_CLOSE,0,0);
    assert(bst_next(event,12,0)==9 && IsWindow(window));
    bst_close();
    assert(!window);
    return 0;
}
