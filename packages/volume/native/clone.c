// Blood 0.0.26 has no copy-on-write clone operation. Never substitute a
// hard link. The caller verifies the clone against the saved digest.
#if defined(__linux__) && !defined(_GNU_SOURCE)
#define _GNU_SOURCE
#endif
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#if defined(__APPLE__) || defined(__linux__)
#include <limits.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/stat.h>
#ifdef __APPLE__
#include <sys/clonefile.h>
#else
#include <linux/fs.h>
#include <sys/ioctl.h>
#endif
#endif

uint64_t bs_clone_image(const uint8_t *from, size_t n, const uint8_t *to, size_t m) {
#if defined(__APPLE__) || defined(__linux__)
    char src[PATH_MAX], dst[PATH_MAX];
    if (!n || !m || n >= sizeof(src) || m >= sizeof(dst) ||
        memchr(from, 0, n) || memchr(to, 0, m)) return 0;
    memcpy(src, from, n);
    src[n] = 0;
    memcpy(dst, to, m);
    dst[m] = 0;
    int in = open(src, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC);
    if (in < 0) return 0;
    struct stat s;
    if (fstat(in, &s) || !S_ISREG(s.st_mode)) {
        close(in);
        return 0;
    }
#ifdef __APPLE__
    int cloned = fclonefileat(in, AT_FDCWD, dst, CLONE_NOOWNERCOPY);
    close(in);
    if (cloned) return 0;
    int out = open(dst, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC);
    if (out < 0) return 2;
#else
    int out = open(dst, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, 0600);
    if (out < 0) {
        close(in);
        return 0;
    }
    int cloned = ioctl(out, FICLONE, in);
    close(in);
    if (cloned) {
        // Only discard our own empty file in the private staging tree.
        struct stat a, b;
        if (!fstat(out, &a) && !lstat(dst, &b) && a.st_dev == b.st_dev &&
            a.st_ino == b.st_ino && a.st_size == 0) unlink(dst);
        close(out);
        return 0;
    }
#endif
    int err = fchmod(out, 0600) || fsync(out);
    return close(out) || err ? 2 : 1;
#else
    (void)from; (void)n; (void)to; (void)m;
    return 0;
#endif
}
