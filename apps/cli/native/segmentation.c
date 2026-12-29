#if !defined(_WIN32) && !defined(_POSIX_C_SOURCE)
#define _POSIX_C_SOURCE 200809L
#endif
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#ifdef _WIN32
#include <wchar.h>
#include <windows.h>
static HMODULE library;
#define segment_symbol GetProcAddress

static const wchar_t *plugin_path(int sam) {
    const wchar_t *path = _wgetenv(sam ? L"BSFM_SAM_LIBRARY" : L"BSFM_SEGMENT_LIBRARY");
    if (!path || !((path[0] >= L'A' && path[0] <= L'Z') || (path[0] >= L'a' && path[0] <= L'z')) ||
        path[1] != L':' || (path[2] != L'\\' && path[2] != L'/')) return NULL;
    return path;
}
#else
#include <dlfcn.h>
static void *library;
#define segment_symbol dlsym

static const char *plugin_path(int sam) {
    const char *path = getenv(sam ? "BSFM_SAM_LIBRARY" : "BSFM_SEGMENT_LIBRARY");
    return path && path[0] == '/' ? path : NULL;
}
#endif

// One owner opens a verified model, runs synchronously, then closes on all paths.
// The model stays alive until close. v1 accepts 1..64 workers as in the CLI.
// Both tensor lengths count floats.
typedef int32_t (*open_fn)(const uint8_t *, size_t, uint32_t);
typedef int32_t (*run_fn)(const float *, size_t, float *, size_t);
typedef int32_t (*close_fn)(void);
static run_fn run_model;
static close_fn close_model;

int32_t bsfm_segment_close(void) {
    if (!library) return 1;
    int ok = !close_model || close_model() == 1;
#ifdef _WIN32
    if (!FreeLibrary(library)) ok = 0;
#else
    if (dlclose(library) != 0) ok = 0;
#endif
    library = NULL;
    run_model = NULL;
    close_model = NULL;
    return ok;
}

static int load_plugin(int sam) {
    if (library || !plugin_path(sam)) return 0;
    // ORT can start telemetry before its C API is callable. Opt out for the
    // process before loading it, then re-read the path after changing environ.
#ifdef _WIN32
    if (_wputenv_s(L"ORT_DISABLE_TELEMETRY", L"1")) return 0;
    const wchar_t *path = plugin_path(sam);
    if (!path) return 0;
    // LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR needs backslashes to find the adjacent runtime.
    wchar_t *native = _wcsdup(path);
    if (!native) return 0;
    for (wchar_t *p = native; *p; ++p) if (*p == L'/') *p = L'\\';
    library = LoadLibraryExW(native, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    free(native);
#else
    if (setenv("ORT_DISABLE_TELEMETRY", "1", 1)) return 0;
    const char *path = plugin_path(sam);
    if (path) library = dlopen(path, RTLD_LOCAL | RTLD_NOW);
#endif
    return library != NULL;
}

int32_t bsfm_segment_open(const uint8_t *model, size_t length, uint32_t threads) {
    if (!model || !length || length > INT_MAX || !threads || threads > 64 || !load_plugin(0)) return 0;
    open_fn start = (open_fn)segment_symbol(library, "bsfm_segment_open_v1");
    run_fn run = (run_fn)segment_symbol(library, "bsfm_segment_run_v1");
    close_fn finish = (close_fn)segment_symbol(library, "bsfm_segment_close_v1");
    if (start && run && finish) {
        close_model = finish;
        if (start(model, length, threads) == 1) {
            run_model = run;
            return 1;
        }
    }
    bsfm_segment_close();
    return 0;
}

int32_t bsfm_segment_run(const float *input, size_t n, float *logits, size_t count) {
    return run_model && input && n == 3*512*512 && logits && count == 150*512*512 &&
           run_model(input, n, logits, count) == 1;
}

// A single CLI job owns the plugin. No native pointer crosses the Blood ABI.
typedef int32_t (*sam_start_fn)(const uint8_t *, size_t, const uint8_t *, size_t,
                                const uint8_t *, size_t, uint32_t, uint32_t);
typedef int32_t (*encode_fn)(const float *, size_t);
typedef int32_t (*decode_fn)(const float *, size_t, float *, size_t, float *, size_t, uint32_t);
static run_fn detect;
static encode_fn encode;
static decode_fn decode;

int32_t bsfm_sam_close(void) {
    detect = NULL;
    encode = NULL;
    decode = NULL;
    return bsfm_segment_close();
}

int32_t bsfm_sam_open(const uint8_t *det, size_t nd, const uint8_t *enc, size_t ne,
                      const uint8_t *dec, size_t nm, uint32_t threads, uint32_t device) {
    if (!load_plugin(1)) return 0;
    sam_start_fn start = (sam_start_fn)segment_symbol(library, "bsfm_sam_open_v1");
    detect = (run_fn)segment_symbol(library, "bsfm_sam_detect_v1");
    encode = (encode_fn)segment_symbol(library, "bsfm_sam_encode_v1");
    decode = (decode_fn)segment_symbol(library, "bsfm_sam_decode_v1");
    close_model = (close_fn)segment_symbol(library, "bsfm_sam_close_v1");
    if (start && detect && encode && decode && close_model &&
        start(det, nd, enc, ne, dec, nm, threads, device) == 1) return 1;
    bsfm_sam_close();
    return 0;
}

int32_t bsfm_sam_detect(const float *data, size_t n, float *boxes, size_t count) {
    return detect && detect(data, n, boxes, count) == 1;
}

int32_t bsfm_sam_encode(const float *data, size_t n) {
    return encode && encode(data, n) == 1;
}

int32_t bsfm_sam_decode(const float *box, size_t n, float *scores, size_t ns, float *masks, size_t nm, uint32_t last) {
    return decode && decode(box, n, scores, ns, masks, nm, last) == 1;
}
