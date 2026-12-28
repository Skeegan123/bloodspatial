// Optional synchronous renderer. The UI thread owns the resident model.
// Only an explicit, absolute library path can opt in to a Vulkan plugin.
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <math.h>

typedef int (*Upload)(const float *, uint64_t, const float *, uint32_t, uint32_t);
typedef int (*Draw)(const float *, uint32_t, uint32_t, float, uint32_t *);
typedef void (*Close)(void);
static Upload upload;
static Draw draw;
static Close release;

#ifdef __APPLE__
extern int bst_metal_upload_v3(const float *, uint64_t, const float *, uint32_t, uint32_t);
extern int bst_metal_draw_v3(const float *, uint32_t, uint32_t, float, uint32_t *);
extern void bst_metal_close_v3(void);
#elif defined(_WIN32)
#include <windows.h>
static HMODULE module;
#define RESOLVE(name) GetProcAddress(module, name)
#else
#include <dlfcn.h>
static void *module;
#define RESOLVE(name) dlsym(module, name)
#endif

static int active;

uint32_t bst_viewer_probe(void) {
#ifdef __APPLE__
    upload = bst_metal_upload_v3;
    draw = bst_metal_draw_v3;
    release = bst_metal_close_v3;
    return 2;
#else
    if (module) return upload && draw && release;
#ifdef _WIN32
    const wchar_t *path = _wgetenv(L"BSTUDIO_VULKAN_LIBRARY");
    if (!path || !path[0] || path[1] != L':' || (path[2] != L'\\' && path[2] != L'/')) return 0;
    module = LoadLibraryExW(path, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
#else
    const char *path = getenv("BSTUDIO_VULKAN_LIBRARY");
    if (!path || path[0] != '/') return 0;
    module = dlopen(path, RTLD_LOCAL | RTLD_NOW);
#endif
    if (!module) return 0;
    upload = (Upload)RESOLVE("bst_vk_upload_v3");
    draw = (Draw)RESOLVE("bst_vk_draw_v3");
    release = (Close)RESOLVE("bst_vk_close_v3");
    return upload && draw && release;
#endif
}

void bst_viewer_clear(void) {
    if (active) release();
    active = 0;
}

void bst_viewer_exit(void) {
    bst_viewer_clear();
    upload = NULL;
    draw = NULL;
    release = NULL;
#ifndef __APPLE__
    if (!module) return;
#ifdef _WIN32
    FreeLibrary(module);
#else
    dlclose(module);
#endif
    module = NULL;
#endif
}

int32_t bst_viewer_upload(const float *rows, size_t n, const float *sh, size_t len, uint32_t degree, uint32_t stride) {
    bst_viewer_clear();
    if (!upload || !draw || !release || !rows || !n ||
        (stride!=16 && stride!=20) || n%stride || n/stride>UINT32_MAX/128 ||
        degree>3 || len!=n/stride*3*degree*(degree+2) || (len && !sh)) return 0;
    if (upload(rows, n/stride, sh, degree, stride) != 1) {
        release();
        return 0;
    }
    active = 1;
    return 1;
}

int32_t bst_viewer_draw(const float *camera, size_t n, uint32_t w, uint32_t h,
                        float focal, uint32_t *rgba, size_t count) {
    if (!active || !camera || n!=26 || !rgba || !w || !h || w>65535 || h>65535 ||
        (uint64_t)w*h!=count || count>33554432 || !(focal>0) || !isfinite(focal)) return 0;
    for (size_t i=0; i<n; ++i) if (!isfinite(camera[i])) return 0;
    // 1 is a complete frame. CPU precision (-1) or a smaller output
    // (-2) can recover a view without abandoning the GPU.
    return draw(camera, w, h, focal, rgba);
}
