// Blood 0.0.26 exposes status-change time but no per-file write counter.
// Zero means unavailable. Never substitute an inode allocation generation.
#include <stdint.h>
#include <stddef.h>

#ifdef __APPLE__
#include <limits.h>
#include <string.h>
#include <sys/attr.h>
#include <unistd.h>
#endif

uint64_t bs_write_generation(const uint8_t *path, size_t length) {
#ifdef __APPLE__
    char name[PATH_MAX];
    if (!length || length >= sizeof(name) || memchr(path, 0, length)) return 0;
    memcpy(name, path, length);
    name[length] = 0;
    struct attrlist request = { .bitmapcount = ATTR_BIT_MAP_COUNT,
        .commonattr = ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_GEN_COUNT };
    struct { uint32_t size; attribute_set_t returned; uint32_t writes; } result = {0};
    if (getattrlist(name, &request, &result, sizeof(result), FSOPT_NOFOLLOW | FSOPT_ATTR_CMN_EXTENDED) ||
        result.size != sizeof(result) || !(result.returned.commonattr & ATTR_CMN_GEN_COUNT)) return 0;
    return (uint64_t)result.writes + 1;
#else
    (void)path; (void)length;
    return 0;
#endif
}
