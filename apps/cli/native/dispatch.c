#include "matcher.h"
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#if defined(_WIN32)
#include <windows.h>
#else
#include <dlfcn.h>
#endif

// A Vulkan build is optional. Only load it by an explicit absolute path,
// never from the capture directory, PATH, or the current working directory.
// Probe on the main thread before spawning any parallel matcher jobs.
typedef int (*bsfm_batch_fn)(const uint8_t *, size_t, const uint32_t *, size_t, uint32_t *);
static bsfm_search_fn vulkan_search;
static bsfm_batch_fn vulkan_batch;
#ifndef __APPLE__
typedef int (*rank_fn)(const float *,size_t,const float *,size_t,const uint32_t *,size_t,uint32_t *,size_t);
static rank_fn vulkan_rank;
#endif
typedef int (*probe_fn)(void);

static int probe_vulkan(void) {
    if (vulkan_search) return 1;
#ifdef _WIN32
    const wchar_t *path = _wgetenv(L"BSFM_VULKAN_LIBRARY");
    if (!path || !path[0] || path[1] != L':' || (path[2] != L'\\' && path[2] != L'/')) return 0;
    HMODULE lib = LoadLibraryExW(path,NULL,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!lib) return 0;
    probe_fn init = (probe_fn)GetProcAddress(lib, "bsfm_vk_init_v1");
    bsfm_search_fn search = (bsfm_search_fn)GetProcAddress(lib, "bsfm_vk_nearest_v1");
    bsfm_batch_fn batch = (bsfm_batch_fn)GetProcAddress(lib, "bsfm_vk_batch_v1");
#else
    const char *path = getenv("BSFM_VULKAN_LIBRARY");
    if (!path || path[0] != '/') return 0;
    void *lib = dlopen(path, RTLD_LOCAL | RTLD_NOW);
    if (!lib) {
        fprintf(stderr, "Vulkan library failed to load: %s\n", dlerror());
        return 0;
    }
    probe_fn init = (probe_fn)dlsym(lib, "bsfm_vk_init_v1");
    bsfm_search_fn search = (bsfm_search_fn)dlsym(lib, "bsfm_vk_nearest_v1");
    bsfm_batch_fn batch = (bsfm_batch_fn)dlsym(lib, "bsfm_vk_batch_v1");
#endif
    if (!init || !search || !init()) {
#ifdef _WIN32
        FreeLibrary(lib);
#else
        dlclose(lib);
#endif
        return 0;
    }
#ifdef _WIN32
    vulkan_rank = (rank_fn)GetProcAddress(lib,"bsfm_vk_rank_v1");
#elif !defined(__APPLE__)
    vulkan_rank = (rank_fn)dlsym(lib,"bsfm_vk_rank_v1");
#endif
    vulkan_batch = batch;
    vulkan_search = search;
    return 1;
}

int bsfm_gpu_probe(uint32_t backend) {
#ifdef __APPLE__
    if (backend == BSFM_METAL) return bsfm_metal_probe();
#endif
    return backend == BSFM_VULKAN && probe_vulkan();
}

int bsfm_gpu_nearest(uint32_t backend, const uint8_t *a, size_t len_a,
                     const uint8_t *b, size_t len_b, uint32_t *out, size_t len_out) {
    size_t na = len_a / 128, nb = len_b / 128;
    if (!a || !b || !out || len_a % 128 || len_b % 128 ||
        na < 2 || nb < 2 || na > 16384 || nb > 16384 || len_out != 3*(na+nb)) {
        fprintf(stderr, "Invalid GPU descriptor extents %zu/%zu/%zu\n", len_a, len_b, len_out);
        return 0;
    }
#ifdef __APPLE__
    if (backend == BSFM_METAL) return bsfm_metal_search(a, na, b, nb, out);
#endif
    return backend == BSFM_VULKAN && vulkan_search && vulkan_search(a, na, b, nb, out);
}

int bsfm_gpu_batch(uint32_t backend, const uint8_t *input, size_t len_input,
                   const uint32_t *jobs, size_t len_jobs, uint32_t *out, size_t len_out) {
    if ((backend != BSFM_METAL && backend != BSFM_VULKAN) || !input || !jobs || !out ||
        len_input % 128 || len_input > 10*BSFM_LENS_MAX*128 ||
        !len_jobs || len_jobs % 4 || len_jobs > 4*BSFM_BATCH_MAX) return 0;
    const size_t count = len_input/128;
    size_t rows = 0;
    for (size_t i = 0; i < len_jobs; i += 4) {
        size_t a = jobs[i], na = jobs[i+1], b = jobs[i+2], nb = jobs[i+3];
        if (na < 2 || na > BSFM_LENS_MAX || a > count || na > count-a ||
            nb < 2 || nb > BSFM_LENS_MAX || b > count || nb > count-b) return 0;
        rows += na+nb;
    }
    if (len_out != 3*rows) return 0;
#ifdef __APPLE__
    if (backend == BSFM_METAL) return bsfm_metal_batch(input, count, jobs, len_jobs/4, out);
#endif
    if (backend != BSFM_VULKAN || !vulkan_search) return 0;
    if (vulkan_batch && vulkan_batch(input, count, jobs, len_jobs/4, out)) return 1;
    // Older plugins without bsfm_vk_batch_v1 or a failed batch fall back to
    // individual GPU searches so callers do not drop to the CPU.
    uint32_t *staged = (uint32_t *)malloc(len_out * sizeof(*staged));
    if (!staged) return 0;
    size_t offset = 0;
    for (size_t i = 0; i < len_jobs; i += 4) {
        size_t a = jobs[i], na = jobs[i+1], b = jobs[i+2], nb = jobs[i+3];
        if (!vulkan_search(input + 128*a, na, input + 128*b, nb, staged + offset)) {
            free(staged);
            return 0;
        }
        offset += 3*(na+nb);
    }
    memcpy(out, staged, len_out * sizeof(*staged));
    free(staged);
    return 1;
}

#ifndef __APPLE__
int bsfm_track_rank(const float *a, size_t la, const float *b, size_t lb,
                    const uint32_t *jobs, size_t len, uint32_t *out, size_t words) {
    return vulkan_rank ? vulkan_rank(a,la,b,lb,jobs,len,out,words) : 0;
}
#endif
