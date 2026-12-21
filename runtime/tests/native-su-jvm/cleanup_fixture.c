#define _GNU_SOURCE
#include <jni.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static int mode;
static _Atomic int forks, kills, reaped;
static _Atomic int64_t ticks;
static _Atomic int children_ready;
static pthread_mutex_t wait_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t wait_changed = PTHREAD_COND_INITIALIZER;
static pid_t fixture_fork(void);
static pid_t fixture_waitpid(pid_t, int *, int);
static int fixture_kill(pid_t, int);
static int fixture_pipe2(int[2], int);
static int fixture_clock(clockid_t, struct timespec *);
static int fixture_poll(struct pollfd *, nfds_t, int);
static int fixture_sleep(const struct timespec *, struct timespec *);
static int fixture_create(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);
static int fixture_attr_init(pthread_attr_t *);
static int fixture_attr_detach(pthread_attr_t *, int);
static int fixture_prctl(int, ...);

#define fork fixture_fork
#define waitpid fixture_waitpid
#define kill fixture_kill
#define pipe2 fixture_pipe2
#define clock_gettime fixture_clock
#define poll fixture_poll
#define nanosleep fixture_sleep
#define pthread_create fixture_create
#define pthread_attr_init fixture_attr_init
#define pthread_attr_setdetachstate fixture_attr_detach
#define prctl fixture_prctl
#include "production.c"
#undef fork
#undef waitpid
#undef kill
#undef pipe2
#undef clock_gettime
#undef poll
#undef nanosleep
#undef pthread_create
#undef pthread_attr_init
#undef pthread_attr_setdetachstate
#undef prctl

/* 0 real fork/exec, 1 timeout, 2 ECHILD, 3 wait EIO, 4 attr failure,
 * 5 detach failure, 6 fork failure, 7 pipe failure, 8 real deferred thread,
 * 9 failed signal. Kernel credential/control operations alone are fixtures. */
static pid_t fixture_fork(void) {
    const int id = atomic_fetch_add(&forks, 1) + 1;
    if (mode == 6) { errno = EAGAIN; return -1; }
    return mode ? 30000 + id : fork();
}
static pid_t fixture_waitpid(pid_t child, int *status, int flags) {
    if (!mode) return waitpid(child, status, flags);
    if (mode == 2) { errno = ECHILD; return -1; }
    if (mode == 3 && !atomic_load(&children_ready)) { errno = EIO; return -1; }
    if (!flags && !atomic_load(&children_ready)) {
        pthread_mutex_lock(&wait_lock);
        while (!atomic_load(&children_ready)) pthread_cond_wait(&wait_changed, &wait_lock);
        pthread_mutex_unlock(&wait_lock);
    }
    if (atomic_load(&children_ready)) {
        if (status) *status = 0;
        atomic_fetch_add(&reaped, 1);
        return child;
    }
    return 0;
}
static int fixture_kill(pid_t child, int signal_number) {
    atomic_fetch_add(&kills, 1);
    if (!mode) return kill(child, signal_number);
    if (mode == 9) { errno = EPERM; return -1; }
    return 0;
}
static int fixture_pipe2(int pipe[2], int flags) {
    if (mode == 7) { errno = EMFILE; return -1; }
    return pipe2(pipe, flags);
}
static int fixture_clock(clockid_t clock, struct timespec *out) {
    if (!mode) return clock_gettime(clock, out);
    const int64_t now = atomic_load(&ticks);
    out->tv_sec = now / 1000; out->tv_nsec = now % 1000 * 1000000;
    return 0;
}
static int fixture_poll(struct pollfd *fds, nfds_t count, int timeout) {
    if (!mode || count) return poll(fds, count, timeout);
    atomic_fetch_add(&ticks, timeout);
    return 0;
}
static int fixture_sleep(const struct timespec *duration, struct timespec *remaining) {
    if (!mode) return nanosleep(duration, remaining);
    atomic_fetch_add(&ticks, duration->tv_sec * 1000 + duration->tv_nsec / 1000000);
    return 0;
}
static int fixture_create(pthread_t *thread, const pthread_attr_t *attr, void *(*start)(void *), void *arg) {
    return mode == 8 ? pthread_create(thread, attr, start, arg) : EAGAIN;
}
static int fixture_attr_init(pthread_attr_t *attr) { return mode == 4 ? EAGAIN : pthread_attr_init(attr); }
static int fixture_attr_detach(pthread_attr_t *attr, int state) { return mode == 5 ? EINVAL : pthread_attr_setdetachstate(attr, state); }
static int fixture_prctl(int option, ...) { (void)option; return 0; }

JNIEXPORT void JNICALL Java_dev_maplesu_manager_runtime_CleanupTest_configure(JNIEnv *env, jclass cls, jint selected) {
    (void)env; (void)cls; mode = selected;
}
JNIEXPORT jint JNICALL Java_dev_maplesu_manager_runtime_CleanupTest_stat(JNIEnv *env, jclass cls, jint what) {
    (void)env; (void)cls;
    return atomic_load(what == 0 ? &forks : what == 1 ? &kills : &reaped);
}
JNIEXPORT void JNICALL Java_dev_maplesu_manager_runtime_CleanupTest_release(JNIEnv *env, jclass cls) {
    (void)env; (void)cls;
    pthread_mutex_lock(&wait_lock);
    atomic_store(&children_ready, 1);
    pthread_cond_broadcast(&wait_changed);
    pthread_mutex_unlock(&wait_lock);
}
