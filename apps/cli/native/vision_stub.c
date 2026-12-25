#include "vision.h"

#ifndef __APPLE__
int32_t bsfm_vision_available(void) { return 0; }

int32_t bsfm_vision_segment(uint32_t quality, uint32_t side, uint32_t rgba,
                           const uint8_t *image, size_t length,
                           uint8_t *rgbx, size_t pixels,
                           uint8_t *plane, size_t capacity,
                           uint32_t *size, size_t dims) {
    (void)quality; (void)side; (void)rgba;
    (void)image; (void)length; (void)rgbx; (void)pixels;
    (void)plane; (void)capacity; (void)size; (void)dims;
    return 0;
}
#endif
