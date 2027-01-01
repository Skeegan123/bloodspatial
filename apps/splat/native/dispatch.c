#ifndef __APPLE__
#include "device.h"
#include <stdio.h>
#include <stdlib.h>

#ifdef _WIN32
#include <windows.h>
#else
#include <dlfcn.h>
#endif

static const BSplatDevice *gpu;
static BSplatState transfer;
static BSplatSH colors;
static BSplatRangePages range_pages;
static int table_available;

// Load only the explicitly configured plugin. In particular, never search
// the input or working directory for executable code.
int bsplat_probe(uint32_t requested, uint32_t policy, uint32_t *buffer, size_t n) {
    if (!buffer || n!=1) return 0;
    *buffer=0;
    gpu = NULL;
    transfer = NULL;
    colors = NULL;
    range_pages = NULL;
    table_available = 0;
    if ((requested != 0 && requested != 2) || !bsplat_valid_policy(policy)) return 0;
#ifdef _WIN32
    const wchar_t *path = _wgetenv(L"BSPLAT_VULKAN_LIBRARY");
    if (!path || !path[0] || path[1] != L':' || (path[2] != L'\\' && path[2] != L'/')) return 0;
    HMODULE lib = LoadLibraryExW(path, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!lib) {
        fprintf(stderr, "Cannot load BloodSplat Vulkan plugin (Win32 %lu)\n", GetLastError());
        return 0;
    }
    BSplatInit init = (BSplatInit)GetProcAddress(lib, "bsplat_vk_init_v2");
#else
    const char *path = getenv("BSPLAT_VULKAN_LIBRARY");
    if (!path || path[0] != '/') return 0;
    void *lib = dlopen(path, RTLD_LOCAL | RTLD_NOW);
    if (!lib) {
        fprintf(stderr, "Cannot load BloodSplat Vulkan plugin: %s\n", dlerror());
        return 0;
    }
    BSplatInit init = (BSplatInit)dlsym(lib, "bsplat_vk_init_v2");
#endif
    if (!init) {
        fprintf(stderr, "BloodSplat Vulkan plugin does not export bsplat_vk_init_v2\n");
        return 0;
    }
    if (policy & BSPLAT_DEGREE) {
#ifdef _WIN32
        colors = (BSplatSH)GetProcAddress(lib, "bsplat_vk_sh_v1");
#else
        colors = (BSplatSH)dlsym(lib, "bsplat_vk_sh_v1");
#endif
        if (!colors) {
            fprintf(stderr, "BloodSplat Vulkan: rebuild the plugin for SH support.\n");
            return 0;
        }
    }
    const BSplatDevice *api = init(policy,buffer);
    if (!api && (policy & BSPLAT_REFINED)) {
        fprintf(stderr, "BloodSplat Vulkan: cannot start regularized training. Check the device and rebuild older plugins.\n");
        return 0;
    }
    if (!api && (policy & BSPLAT_LIMIT_STRETCH)) {
        fprintf(stderr, "BloodSplat Vulkan: cannot start with --limit-stretch. Check the device and rebuild older plugins.\n");
        return 0;
    }
    if (!api || !api->load || !api->surfaces || !api->step || !api->window ||
        !api->gather || !api->replace || !api->finish || !api->model_block || !api->close) return 0;
    if (atexit(api->close)) { api->close(); return 0; }
#ifdef _WIN32
    transfer = (BSplatState)GetProcAddress(lib, "bsplat_vk_state_v1");
#else
    transfer = (BSplatState)dlsym(lib, "bsplat_vk_state_v1");
#endif
    const char *pages = getenv("BSPLAT_VULKAN_RANGE_PAGES");
    // New plugins negotiate per-view layout. Set BSPLAT_VULKAN_RANGE_PAGES=0 for dense uploads.
    if (!pages || (pages[0]=='1' && !pages[1])) {
#ifdef _WIN32
        range_pages = (BSplatRangePages)GetProcAddress(lib, "bsplat_vk_range_pages_v1");
#else
        range_pages = (BSplatRangePages)dlsym(lib, "bsplat_vk_range_pages_v1");
#endif
    }
    // Never pass a packed target with a correction table to an old plugin.
    typedef int (*TableProbe)(void);
    const char *setting = getenv("BSPLAT_EXPOSURE_TABLE");
    if (!setting || (setting[0]=='1' && !setting[1])) {
#ifdef _WIN32
        TableProbe supported = (TableProbe)GetProcAddress(lib, "bsplat_vk_exposure_table_v1");
#else
        TableProbe supported = (TableProbe)dlsym(lib, "bsplat_vk_exposure_table_v1");
#endif
        table_available = supported && supported()==1;
    }
    gpu = api;
    return 2;
}

int bsplat_sh(uint32_t first, uint32_t upload, float *rest, size_t n, float *moments, size_t nm) {
    return gpu && colors && colors(first,upload,rest,n,moments,nm)==1;
}

int bsplat_exposure_table_available(void) { return gpu && table_available; }

int bsplat_state_available(void) { return gpu && transfer; }

int bsplat_state(uint32_t first, uint32_t active, uint32_t restore, float *rows, size_t n,
                 float *adam, size_t nm, float *votes, size_t nv) {
    return gpu && transfer && transfer(first,active,restore,rows,n,adam,nm,votes,nv)==1;
}

int bsplat_load(uint32_t w, uint32_t h, uint32_t mode, uint32_t refs, uint32_t cap, const float *model, size_t n) {
    return gpu && gpu->load(w, h, mode, refs, cap, model, n);
}
int bsplat_surfaces(const float *rows, size_t n) {
    if (!gpu || gpu->surfaces(rows, n)!=1) return 0;
    return range_pages && range_pages()==1 ? 2 : 1;
}
int bsplat_step(const float *camera, size_t nc, const float *target, size_t nt,
                const uint32_t *packed, size_t np, uint32_t bits, uint32_t denom, float rate,
                const float *ranges, size_t count, float *rgb, size_t nr, uint32_t *stats, size_t ns) {
    // Preserve the distinct tile-overflow error.
    return gpu ? gpu->step(camera, nc, target, nt, packed, np, bits, denom, rate,
                           ranges, count, rgb, nr, stats, ns) : 0;
}
int bsplat_window(float *metrics, size_t nm, float *logits, size_t n, uint32_t last) {
    return gpu && gpu->window(metrics, nm, logits, n, last);
}
int bsplat_gather(const uint32_t *ids, size_t n, float *rows, size_t nr) {
    return gpu && gpu->gather(ids, n, rows, nr);
}
int bsplat_replace(const uint32_t *ids, size_t n, const float *rows, size_t nr, uint32_t active) {
    return gpu && gpu->replace(ids, n, rows, nr, active);
}
int bsplat_finish(uint32_t count) {
    return gpu && gpu->finish(count);
}
int bsplat_model_block(uint32_t first, uint32_t upload, float *rows, size_t n) {
    return gpu && gpu->model_block(first, upload, rows, n);
}
#endif
