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

// Visibility policies 0, 1 and 2 select nearest, surface and clearance.
// An unsupported policy must fail at probe time.
typedef const BSplatDevice *(*BSplatInit)(uint32_t);
#endif
