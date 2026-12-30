/* Blood 0.0.26 has no destination-volume free space query. Report bytes
 * available to this caller. Zero also represents an unavailable query. */
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
#else
#include <sys/statvfs.h>
#include <sys/stat.h>
#endif

uint64_t bsfm_available_bytes(const uint8_t *path, size_t length) {
    if (!length || length > INT_MAX || memchr(path, 0, length)) return 0;
#ifdef _WIN32
    /* A bare drive selects that drive's current directory. Appending
       a separator would query its root, possibly on another volume. */
    if (length == 2 && path[1] == ':') return 0;
    int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)path, (int)length, NULL, 0);
    if (count <= 0 || count > 32766) return 0;
    wchar_t *name = calloc((size_t)count + 2, sizeof(*name));
    if (!name) return 0;
    ULARGE_INTEGER available = {0};
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)path, (int)length, name, count) == count) {
        for (int i = 0; i < count; ++i) if (name[i] == L'/') name[i] = L'\\';
        /* The trailing separator is required for UNC directories. */
        if (name[count - 1] != L'\\') name[count] = L'\\';
        if (!GetDiskFreeSpaceExW(name, &available, NULL, NULL)) available.QuadPart = 0;
    }
    free(name);
    return available.QuadPart;
#else
    char *name = malloc(length + 1);
    if (!name) return 0;
    memcpy(name, path, length);
    name[length] = 0;
    struct stat st;
    struct statvfs fs;
    int ok = !stat(name, &st) && S_ISDIR(st.st_mode) && !statvfs(name, &fs);
    free(name);
    if (!ok || !fs.f_frsize || fs.f_bavail > fs.f_blocks || fs.f_bavail > UINT64_MAX / fs.f_frsize) return 0;
    return (uint64_t)fs.f_bavail * fs.f_frsize;
#endif
}
