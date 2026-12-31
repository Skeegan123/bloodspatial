// Standalone hidden-window test from a developer prompt in this directory.
// clang++ -std=c++17 windows_tests.cpp -o input.exe -lgdi32 -luser32 -lgdiplus -lcomdlg32 -lole32 -lshell32 -lpsapi
#include <assert.h>
#include "windows.cpp"

static void draw_controls(const char *label) {
    assert(bst_begin(800,540,1.0));
    if (label) {
        bst_control((const uint8_t *)"recording",9,(const uint8_t *)label,strlen(label),18,100,112,36,2);
        bst_control((const uint8_t *)"status",6,(const uint8_t *)"Job completed",13,0,0,800,1,4);
    }
    bst_end();
}

int main() {
    assert(bst_open(800,540,2) == 1 && window);
    draw_controls("New walk");
    Control *c = controls;
    assert(c && c->next && c->next->text && !c->next->next);
    assert(c->focused && !c->text && c->handle && c->next->handle);
    WCHAR value[128];
    assert(GetClassNameW(c->handle,value,128) > 0 && !_wcsicmp(value,L"Button"));
    assert(GetWindowTextW(c->handle,value,128) > 0 && !wcscmp(value,L"New walk"));
    assert(GetClassNameW(c->next->handle,value,128) > 0 && !_wcsicmp(value,L"Static"));
    assert(GetWindowTextW(c->next->handle,value,128) > 0 && !wcscmp(value,L"Job completed"));

    // Real pointer events go to the renderer. An accessibility invocation
    // synthesizes exactly one click at the center of the corresponding zone.
    assert(SendMessageW(c->handle,WM_NCHITTEST,0,0) == HTTRANSPARENT);
    SendMessageW(c->next->handle,BM_CLICK,0,0);
    assert(!invoked);
    SendMessageW(c->handle,BM_CLICK,0,0);
    assert(invoked == c);
    double event[12];
    assert(bst_next(event,12,0) == 1 && fabs(event[0]-74)<1 && fabs(event[1]-118)<1 && event[6]==1);
    assert(!invoked);

    // An invocation must not carry across a relabel or a removed control.
    SendMessageW(c->handle,BM_CLICK,0,0);
    assert(invoked);
    draw_controls("Cancel");
    assert(!invoked);
    assert(GetWindowTextW(controls->handle,value,128) > 0 && !wcscmp(value,L"Cancel"));
    SendMessageW(controls->handle,BM_CLICK,0,0);
    draw_controls(nullptr);
    assert(!controls && !invoked);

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
