#ifndef BSPLAT_DEVICE_H
#define BSPLAT_DEVICE_H
#include <stddef.h>
#include <stdint.h>

// Mirror spatial.splat. The per-view reference guard is independent of
// model size. Even the largest Adam buffer fits a 32-bit byte offset.
#define BSPLAT_MAX_SPLATS 4000000u
#define BSPLAT_MAX_REFERENCES 16000000u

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

typedef const BSplatDevice *(*BSplatInit)(uint32_t);
#endif
