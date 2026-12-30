#pragma once
#include <stddef.h>
#include <stdint.h>

// The two input buffers contain 128 bytes per descriptor. Output is a
// contiguous list of (index, best d², second d²) for A, then B. All
// pointers are borrowed for one synchronous call from a task-pool worker.
enum { BSFM_CPU = 0, BSFM_METAL = 1, BSFM_VULKAN = 2 };
typedef int (*bsfm_search_fn)(const uint8_t *, size_t, const uint8_t *, size_t, uint32_t *);

int bsfm_gpu_probe(uint32_t backend);
int bsfm_gpu_nearest(uint32_t backend, const uint8_t *a, size_t len_a,
                     const uint8_t *b, size_t len_b, uint32_t *out, size_t len_out);

// At most four preview references plus the current image, each with two
// lenses. For each reference search both the normal and exchanged lenses.
// Jobs are (start A, count A, start B, count B) in descriptor units over
// one read-only input. Output concatenates the ordinary A-then-B triples.
enum { BSFM_BATCH_MAX = 16, BSFM_LENS_MAX = 640 };
int bsfm_gpu_batch(uint32_t backend, const uint8_t *input, size_t len_input,
                   const uint32_t *jobs, size_t len_jobs, uint32_t *out, size_t len_out);

#ifdef __APPLE__
int bsfm_metal_probe(void);
int bsfm_metal_batch(const uint8_t *, size_t, const uint32_t *, size_t, uint32_t *);
int bsfm_metal_search(const uint8_t *, size_t, const uint8_t *, size_t, uint32_t *);
#endif

// Return 1 only for a complete proposal batch, -1 for an unsupported
// Metal device and 0 on invalid input, allocation or command failure.
int bsfm_track_rank(const float *a, size_t la, const float *b, size_t lb,
                    const uint32_t *jobs, size_t len, uint32_t *out, size_t words);
