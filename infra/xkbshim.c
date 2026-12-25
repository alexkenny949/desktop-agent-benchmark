/* LD_PRELOAD shim: the X server runs "/usr/bin/xkbcomp" through /bin/sh.
 * In this container /usr/bin is read-only, so rewrite that path to the
 * user-space sysroot copy. Nothing else is changed. */
#define _GNU_SOURCE
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <stdio.h>

static char *rewrite(const char *s) {
    const char *from = "/usr/bin/xkbcomp";
    const char *to = getenv("XKBCOMP_PATH");
    const char *p = to ? strstr(s, from) : NULL;
    if (!p) return NULL;
    size_t n = strlen(s) - strlen(from) + strlen(to) + 1;
    char *out = malloc(n);
    size_t pre = (size_t)(p - s);
    memcpy(out, s, pre);
    strcpy(out + pre, to);
    strcat(out, p + strlen(from));
    return out;
}

int execl(const char *path, const char *arg, ...) {
    char *argv[64];
    int i = 0;
    va_list ap;
    argv[i++] = (char *)arg;
    va_start(ap, arg);
    while (i < 63) {
        char *a = va_arg(ap, char *);
        argv[i++] = a;
        if (!a) break;
    }
    va_end(ap);
    argv[63] = NULL;
    for (int j = 0; argv[j]; j++) {
        char *r = rewrite(argv[j]);
        if (r) argv[j] = r;
    }
    return execv(path, argv);
}
