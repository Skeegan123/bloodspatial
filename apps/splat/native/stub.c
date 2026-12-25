#ifndef __APPLE__
#include <stdint.h>
#include <stddef.h>
int bsplat_probe(uint32_t surface) { return 0; }
int bsplat_load(uint32_t w,uint32_t h,uint32_t mode,uint32_t maxRefs,uint32_t cap,const float *model,size_t n) { return 0; }
int bsplat_finish(uint32_t count) { return 0; }
int bsplat_model_block(uint32_t first,uint32_t upload,float *rows,size_t n) { return 0; }
int bsplat_step(const float *camera,size_t nc,const float *target,size_t nt,const uint32_t *packed,size_t np,uint32_t bits,uint32_t denom,float rate,
                const float *ranges, size_t countRanges, float *rgb,size_t nr,uint32_t *stats,size_t ns) { return 0; }
int bsplat_surfaces(const float *rows, size_t n) { return 0; }
int bsplat_window(float *metrics, size_t nm, float *logits, size_t n, uint32_t last) { return 0; }
int bsplat_gather(const uint32_t *sources, size_t n, float *rows, size_t nr) { return 0; }
int bsplat_replace(const uint32_t *slots, size_t n, const float *rows, size_t nr, uint32_t active) { return 0; }
#endif
