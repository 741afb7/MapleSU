// SPDX-License-Identifier: GPL-3.0-only
/* Actual bounded reader/cleanup; only OS and graph-selection boundaries mocked. */
#define _GNU_SOURCE
#include "work_layout.h"
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>

static unsigned char module[16];
static int present, first_open_error, second_open_error, mkdir_error, mount_error;
static int read_error, interrupted, close_error, unmount_error, remove_error;
static int allocation_error, growth_error, select_error;
static unsigned int opens, closes, directories, mounts, unmounts, removes, selections, live;
static size_t available, delivered;
static char order[32];
static size_t steps;

static void mark(char value) { assert(steps + 1 < sizeof(order)); order[steps++] = value; }
void *__real_malloc(size_t);
void *__real_realloc(void *, size_t);
void __real_free(void *);
void *__wrap_malloc(size_t bytes) {
    if (allocation_error) return NULL;
    void *result = __real_malloc(bytes); assert(result); ++live; return result;
}
void *__wrap_realloc(void *data, size_t bytes) {
    assert(data && live == 1 && bytes <= 64U * 1024U * 1024U);
    return growth_error ? NULL : __real_realloc(data, bytes);
}
void __wrap_free(void *data) { if (data) { assert(live == 1); --live; } __real_free(data); }
int __wrap_open(const char *path, int flags, ...) {
    assert(!strcmp(path, "/sys/kernel/btf/vmlinux"));
    assert(flags == (O_RDONLY | O_CLOEXEC | O_NOFOLLOW)); mark('O');
    const int error = opens++ ? second_open_error : first_open_error;
    if (error) { errno = error; return -1; }
    return 7;
}
ssize_t __wrap_read(int fd, void *buffer, size_t bytes) {
    assert(fd == 7 && buffer && bytes);
    if (interrupted) { interrupted = 0; errno = EINTR; return -1; }
    if (read_error) { errno = read_error; return -1; }
    const size_t count = available < bytes ? available : bytes;
    memset(buffer, 'Q', count); available -= count; delivered += count; return (ssize_t)count;
}
int __wrap_close(int fd) {
    assert(fd == 7); ++closes; mark('C');
    if (close_error) { errno = close_error; return -1; } return 0;
}
int __wrap_mkdir(const char *path, mode_t mode) {
    assert(!strcmp(path, "/sys") && mode == 0755); ++directories; mark('D');
    if (mkdir_error) { errno = mkdir_error; return -1; } return 0;
}
int __wrap_mount(const char *source, const char *path, const char *type,
    unsigned long flags, const void *data) {
    assert(!strcmp(source, "sysfs") && !strcmp(path, "/sys") && !strcmp(type, "sysfs") && !data);
    assert(flags == (MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC)); ++mounts; mark('M');
    if (mount_error) { errno = mount_error; return -1; } return 0;
}
int __wrap_umount2(const char *path, int flags) {
    assert(!strcmp(path, "/sys") && !flags); ++unmounts; mark('U');
    if (unmount_error) { errno = unmount_error; return -1; } return 0;
}
int __wrap_rmdir(const char *path) {
    assert(!strcmp(path, "/sys")); ++removes; mark('X');
    if (remove_error) { errno = remove_error; return -1; } return 0;
}
int msu_bridge_variant_present(const unsigned char *data, size_t bytes) {
    assert(data == module && bytes == sizeof(module)); return present;
}
int msu_bridge_variant_select(unsigned char *data, size_t *bytes,
    const unsigned char *btf, size_t btf_bytes) {
    assert(data == module && *bytes == sizeof(module)); ++selections; mark('S');
    assert((btf && btf_bytes == delivered) || (!btf && !btf_bytes));
    if (btf) assert(btf[0] == 'Q' && btf[btf_bytes - 1] == 'Q');
    return select_error ? select_error : btf ? 1 : 0;
}
static void reset(void) {
    assert(!live);
    present = 1; first_open_error = second_open_error = mkdir_error = mount_error = 0;
    read_error = interrupted = close_error = unmount_error = remove_error = 0;
    allocation_error = growth_error = select_error = 0;
    opens = closes = directories = mounts = unmounts = removes = selections = 0;
    available = 8; delivered = steps = 0; memset(order, 0, sizeof(order));
}
static int execute(void) {
    size_t bytes = sizeof(module);
    const int result = msu_load_bridge_layout(module, &bytes);
    assert(bytes == sizeof(module) && !live); return result;
}
int main(void) {
    reset(); present = 0; assert(execute() == 0 && !opens && !selections);
    reset(); present = -EPROTO; assert(execute() == -EPROTO && !opens);
    reset(); assert(execute() == 1 && !strcmp(order, "OCS") && !mounts && closes == 1);
    reset(); first_open_error = ENOENT; interrupted = 1;
    assert(execute() == 1 && !strcmp(order, "ODMOCUXS"));
    reset(); first_open_error = ENOENT; mkdir_error = EEXIST;
    assert(execute() == 1 && !strcmp(order, "ODMOCUS") && !removes);
    reset(); first_open_error = second_open_error = ENOENT;
    assert(execute() == 0 && !strcmp(order, "ODMOUXS") && !closes && selections == 1);
    reset(); first_open_error = EACCES;
    assert(execute() == -EACCES && !directories && !selections);
    reset(); first_open_error = ENOENT; mkdir_error = EACCES;
    assert(execute() == -EACCES && !mounts && !selections);
    reset(); first_open_error = ENOENT; mount_error = EPERM; remove_error = EBUSY;
    assert(execute() == -EPERM && !strcmp(order, "ODMX") && removes == 1 && !unmounts);
    reset(); first_open_error = ENOENT; read_error = EIO;
    assert(execute() == -EIO && !strcmp(order, "ODMOCUX") && !selections);
    reset(); first_open_error = ENOENT; close_error = EIO;
    assert(execute() == -EIO && unmounts == 1 && removes == 1 && !selections);
    reset(); first_open_error = ENOENT; unmount_error = EBUSY;
    assert(execute() == -EBUSY && removes == 1 && !selections);
    reset(); first_open_error = ENOENT; remove_error = EACCES;
    assert(execute() == -EACCES && unmounts == 1 && !selections);
    reset(); available = 0; assert(execute() == -EINVAL && closes == 1 && !selections);
    reset(); allocation_error = 1; assert(execute() == -ENOMEM && closes == 1 && !selections);
    reset(); growth_error = 1; available = 65537;
    assert(execute() == -ENOMEM && delivered == 65536 && !selections);
    reset(); available = 64U * 1024U * 1024U;
    assert(execute() == 1 && delivered == 64U * 1024U * 1024U && selections == 1);
    reset(); available = 64U * 1024U * 1024U + 1;
    assert(execute() == -EFBIG && delivered == 64U * 1024U * 1024U + 1 && !selections);
    reset(); select_error = -EPROTO; assert(execute() == -EPROTO && closes == 1);
    assert(msu_load_bridge_layout(module, NULL) == -EINVAL);
    puts("PASS 20 bounded BTF reader, original-error and cleanup cases");
    return 0;
}
