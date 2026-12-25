/* LD_PRELOAD path-mapping shim for at-spi-bus-launcher on a host without root.
 *
 * at-spi-bus-launcher (at-spi2-core 2.56, Debian) has two paths compiled in:
 * /usr/bin/dbus-daemon and /usr/share/defaults/at-spi2/accessibility.conf. On this
 * host both exist only in the user-space sysroot. PATHSHIM_MAP="from=to;from=to"
 * rewrites those prefixes in exec* paths and arguments and in access/stat/open
 * calls. Nothing else is changed. Build:
 *   gcc -shared -fPIC -O2 -o pathshim.so pathshim.c -ldl
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static char *map_path(const char *s) {
    const char *m = getenv("PATHSHIM_MAP");
    if (!s || !m) return NULL;
    char *copy = strdup(m), *save = NULL, *out = NULL;
    for (char *pair = strtok_r(copy, ";", &save); pair; pair = strtok_r(NULL, ";", &save)) {
        char *eq = strchr(pair, '=');
        if (!eq) continue;
        *eq = 0;
        const char *from = pair, *to = eq + 1;
        const char *p = strstr(s, from);
        if (!p) continue;
        size_t pre = (size_t)(p - s);
        out = malloc(strlen(s) - strlen(from) + strlen(to) + 1);
        memcpy(out, s, pre);
        strcpy(out + pre, to);
        strcat(out, p + strlen(from));
        break;
    }
    free(copy);
    return out;
}

static const char *P(const char *s) { char *r = map_path(s); return r ? r : s; }

static char **map_argv(char *const argv[]) {
    int n = 0;
    while (argv && argv[n]) n++;
    char **out = calloc(n + 1, sizeof(char *));
    for (int i = 0; i < n; i++) out[i] = (char *)P(argv[i]);
    return out;
}

#define REAL(ret, name, ...) static ret (*real)(__VA_ARGS__) = NULL; if (!real) real = dlsym(RTLD_NEXT, name)

int execve(const char *path, char *const argv[], char *const envp[]) {
    REAL(int, "execve", const char *, char *const[], char *const[]);
    return real(P(path), map_argv(argv), envp);
}
int execv(const char *path, char *const argv[]) {
    REAL(int, "execv", const char *, char *const[]);
    return real(P(path), map_argv(argv));
}
int execvp(const char *file, char *const argv[]) {
    REAL(int, "execvp", const char *, char *const[]);
    return real(P(file), map_argv(argv));
}
int execvpe(const char *file, char *const argv[], char *const envp[]) {
    REAL(int, "execvpe", const char *, char *const[], char *const[]);
    return real(P(file), map_argv(argv), envp);
}
int posix_spawn(pid_t *pid, const char *path, const posix_spawn_file_actions_t *fa, const posix_spawnattr_t *at,
                char *const argv[], char *const envp[]) {
    REAL(int, "posix_spawn", pid_t *, const char *, const posix_spawn_file_actions_t *, const posix_spawnattr_t *,
         char *const[], char *const[]);
    return real(pid, P(path), fa, at, map_argv(argv), envp);
}
int posix_spawnp(pid_t *pid, const char *file, const posix_spawn_file_actions_t *fa, const posix_spawnattr_t *at,
                 char *const argv[], char *const envp[]) {
    REAL(int, "posix_spawnp", pid_t *, const char *, const posix_spawn_file_actions_t *, const posix_spawnattr_t *,
         char *const[], char *const[]);
    return real(pid, P(file), fa, at, map_argv(argv), envp);
}
int access(const char *path, int mode) {
    REAL(int, "access", const char *, int);
    return real(P(path), mode);
}
int faccessat(int dirfd, const char *path, int mode, int flags) {
    REAL(int, "faccessat", int, const char *, int, int);
    return real(dirfd, P(path), mode, flags);
}
int stat(const char *path, struct stat *st) {
    REAL(int, "stat", const char *, struct stat *);
    return real(P(path), st);
}
int lstat(const char *path, struct stat *st) {
    REAL(int, "lstat", const char *, struct stat *);
    return real(P(path), st);
}
int fstatat(int dirfd, const char *path, struct stat *st, int flags) {
    REAL(int, "fstatat", int, const char *, struct stat *, int);
    return real(dirfd, P(path), st, flags);
}
int open(const char *path, int flags, ...) {
    REAL(int, "open", const char *, int, ...);
    mode_t mode = 0;
    if (flags & (O_CREAT | O_TMPFILE)) { va_list ap; va_start(ap, flags); mode = va_arg(ap, mode_t); va_end(ap); }
    return real(P(path), flags, mode);
}
int openat(int dirfd, const char *path, int flags, ...) {
    REAL(int, "openat", int, const char *, int, ...);
    mode_t mode = 0;
    if (flags & (O_CREAT | O_TMPFILE)) { va_list ap; va_start(ap, flags); mode = va_arg(ap, mode_t); va_end(ap); }
    return real(dirfd, P(path), flags, mode);
}
