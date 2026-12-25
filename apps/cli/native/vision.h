#pragma once
#include <stddef.h>
#include <stdint.h>

int32_t bsfm_vision_available(void);
// A single unrotated PNG or opaque RGBA8 bitmap. On success the first
// width*height bytes of plane contain Vision's raw one-channel prediction.
// For PNG input, an optional RGBX8 copy supports another view of the pair.
int32_t bsfm_vision_segment(uint32_t quality, uint32_t side, uint32_t rgba,
                           const uint8_t *image, size_t length,
                           uint8_t *rgbx, size_t pixels,
                           uint8_t *plane, size_t capacity,
                           uint32_t *size, size_t dims);
