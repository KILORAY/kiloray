// ReDroid returns a placeholder for path-based getfilecon. Android 16 Zygote
// needs the real, kernel-provided label to relabel private /data mounts.
// No changes to setfilecon, access checks, or app directory isolation.
#include <stdlib.h>
#include <sys/xattr.h>
#include <limits.h>
int getfilecon(const char *path, char **out) {
    *out = NULL;
    ssize_t n = getxattr(path, "security.selinux", NULL, 0);
    if (n <= 0 || n >= INT_MAX) return -1;
    char *value = calloc((size_t)n + 1, 1);
    if (!value) return -1;
    n = getxattr(path, "security.selinux", value, (size_t)n);
    if (n <= 0) {
        free(value);
        return -1;
    }
    *out = value;
    return (int)n;
}
