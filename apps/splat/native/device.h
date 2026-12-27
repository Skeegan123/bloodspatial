#ifndef BSPLAT_DEVICE_H
#define BSPLAT_DEVICE_H
#include <stddef.h>
#include <stdint.h>

// Mirror spatial.splat. The per-view reference guard is independent of
// model size. Even the largest Adam buffer fits a 32-bit byte offset.
#define BSPLAT_MAX_SPLATS (UINT32_MAX/128u)
#define BSPLAT_MAX_REFERENCES (UINT32_MAX/48u)

// Preserve old checkpoint bytes. Only IDs above the consecutive integer
// range of a float use the negative excess over 2^24 in color.w.
static inline float bsplat_seed(uint32_t id) {
    return id<=16777216u ? (float)id : -(float)(id-16777216u);
}

static inline double bsplat_seed_id(float code) {
    // Check before adding the offset. A tiny fraction can disappear
    // even when the addition itself uses double precision.
    if (!(code>=-16777216.0f && code<=16777216.0f) || code!=(float)(int32_t)code) return -1.0;
    return code<0 ? 16777216.0-(double)code : (double)code;
}

// Mirror spatial.splat.valid_dimensions before multiplying dimensions.
// The packed bit offset (48 bits/pixel), staging bytes and a 32-lane
// subtotal of full-frame tile footprints all fit in uint32_t.
static inline int bsplat_valid_dimensions(uint32_t w, uint32_t h) {
    return w && h && w<=65535 && h<=65535 && w*h<=33554432;
}

// Keep X within the Vulkan portable limit, even on devices with a larger
// X range. Balance rows to launch at most a few padded groups.
typedef struct { uint32_t x, y; } BSplatGrid;
static inline BSplatGrid bsplat_grid(uint32_t count) {
    uint32_t groups=(count+127u)/128u;
    uint32_t rows=1u+(groups-1u)/65535u;
    BSplatGrid grid={(groups+rows-1u)/rows,rows};
    return grid;
}

// One synchronous training or replay session per process. All slice lengths
// count elements. Version the entry point whenever a signature or layout changes.
typedef struct {
    int (*load)(uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, const float *, size_t);
    int (*surfaces)(const float *, size_t);
    int (*step)(const float *, size_t, const float *, size_t, const uint32_t *, size_t,
                uint32_t, uint32_t, float, const float *, size_t, float *, size_t, uint32_t *, size_t);
    int (*window)(float *, size_t, float *, size_t, uint32_t);
    int (*gather)(const uint32_t *, size_t, float *, size_t);
    int (*replace)(const uint32_t *, size_t, const float *, size_t, uint32_t);
    int (*finish)(uint32_t);
    int (*model_block)(uint32_t, uint32_t, float *, size_t);
    void (*close)(void);
} BSplatDevice;

// The low two bits select nearest (0), surface (1) or clearance (2).
// Bit 2 limits stretch. Bits 3 and 4 select the stored SH degree. Fail closed at probe time on any other bits.
#define BSPLAT_LIMIT_STRETCH 4u
#define BSPLAT_DEGREE 24u
#define BSPLAT_MODEL_BLOCK 4096u
static inline int bsplat_valid_policy(uint32_t policy) {
    return (policy & ~(BSPLAT_LIMIT_STRETCH | BSPLAT_DEGREE)) <= 2u;
}
// Optional checkpoint extension. Lengths count floats. A read never
// clears density votes or ends training. Restoration writes contiguous
// blocks after a fresh load and before submitting any optimizer steps.
typedef int (*BSplatState)(uint32_t, uint32_t, uint32_t, float *, size_t, float *, size_t, float *, size_t);

static inline int bsplat_state_shape(uint32_t first, uint32_t active, uint32_t restore,
                                     size_t n, size_t nm, size_t nv, uint32_t live, uint32_t cap, uint32_t collect) {
    return restore<=1 && active && active<=cap && first<active && (restore ? active>=live : active==live) &&
           n && n%16==0 && n/16<=active-first && nm==2*n && (!nv || (collect && nv==n/4));
}

// Optional SH extension. Model blocks carry just the channel-major PLY
// coefficients. Training blocks additionally contain interleaved Adam
// moments per coefficient and two accumulated weights per band.
typedef int (*BSplatSH)(uint32_t, uint32_t, float *, size_t, float *, size_t);

// Optional bsplat_vk_range_pages_v1, called after a successful surfaces
// upload. On success, step also accepts a shorter Bounds slice. Its first
// ceil(w/8)*ceil(h/8) words are u32 offsets from the start of the slice.
// Zero means the tile has no measurements. Nonzero offsets address
// consecutive 64-float pages in tile order, indexed by x+8*y within a page.
typedef int (*BSplatRangePages)(void);

typedef const BSplatDevice *(*BSplatInit)(uint32_t, uint32_t *);
#endif
