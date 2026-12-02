#include "../ultra/bridge/sdk_call_scope.cpp"
#include <cstdio>
#include <thread>

namespace fixture {
struct Event {
    std::mutex mutex;
    std::condition_variable changed;
    bool signaled = false;
    void signal() { std::lock_guard lock(mutex); signaled = true; changed.notify_all(); }
    void wait() { std::unique_lock lock(mutex); changed.wait(lock, [&] { return signaled; }); }
};
Event fork_locked, waiter_inside, parent_fork_returned;
std::atomic<int64_t> main_deadline{0}, waiter_deadline{0};
std::atomic<pid_t> main_tid{0}, intercept_tid{0};
std::atomic<unsigned> wait_kind{0};
std::atomic<int> held_error{0};
bool coordinate_fork = false;
int64_t now() {
    timespec value{};
    clock_gettime(CLOCK_MONOTONIC, &value);
    return int64_t(value.tv_sec) * INT64_C(1000000000) + value.tv_nsec;
}
}
extern "C" int64_t maplesu_request_operation_deadline_nanos() noexcept {
    return syscall(SYS_gettid) == fixture::main_tid.load() ? fixture::main_deadline.load() : fixture::waiter_deadline.load();
}
extern "C" int64_t maplesu_request_set_operation_deadline_nanos(int64_t value) noexcept {
    return syscall(SYS_gettid) == fixture::main_tid.load() ?
        fixture::main_deadline.exchange(value) : fixture::waiter_deadline.exchange(value);
}
extern "C" int __real_pthread_mutex_lock(pthread_mutex_t*);
extern "C" int __wrap_pthread_mutex_lock(pthread_mutex_t* mutex) {
    if (!fixture::intercept_tid.load() || syscall(SYS_gettid) != fixture::intercept_tid.load())
        return __real_pthread_mutex_lock(mutex);
    fixture::intercept_tid = 0;
    // This is libc++ timed_mutex's real internal mutex, obtained from the
    // actual call boundary. No object layout or private offset is assumed.
    const int result = __real_pthread_mutex_lock(mutex);
    fixture::held_error = result;
    fixture::wait_kind = 1;
    fixture::waiter_inside.signal();
    fixture::parent_fork_returned.wait();
    return result;
}
extern "C" int __real_pthread_mutex_clocklock(pthread_mutex_t*, clockid_t, const timespec*);
extern "C" int __wrap_pthread_mutex_clocklock(pthread_mutex_t* mutex, clockid_t clock, const timespec* deadline) {
    if (fixture::intercept_tid.load() && syscall(SYS_gettid) == fixture::intercept_tid.load()) {
        fixture::intercept_tid = 0;
        fixture::wait_kind = 2;
        fixture::waiter_inside.signal();
        fixture::parent_fork_returned.wait();
    }
    return __real_pthread_mutex_clocklock(mutex, clock, deadline);
}
extern "C" int __real_pipe2(int* fds, int flags) { return pipe2(fds, flags); }
extern "C" int __real_close(int fd) { return close(fd); }
extern "C" pid_t __real_waitpid(pid_t child, int* status, int flags) { return waitpid(child, status, flags); }
extern "C" pid_t __real_fork() {
    if (fixture::coordinate_fork) {
        fixture::fork_locked.signal();
        fixture::waiter_inside.wait();
    }
    const auto child = fork();
    if (child && fixture::coordinate_fork) fixture::parent_fork_returned.signal();
    return child;
}
int main() {
    fixture::coordinate_fork = true;
    fixture::main_tid = static_cast<pid_t>(syscall(SYS_gettid));
    fixture::main_deadline = fixture::now() + INT64_C(2000000000);
    std::thread waiter([] {
        fixture::fork_locked.wait();
        fixture::waiter_deadline = fixture::now() + INT64_C(2000000000);
        fixture::intercept_tid = static_cast<pid_t>(syscall(SYS_gettid));
        RegistryLock lock;
        (void)lock.acquire_close();
    });
    const auto child = __wrap_fork();
    if (!child) _exit(0); // Reaching here requires RegistryLock's child unlock.
    if (child < 0) {
        fixture::parent_fork_returned.signal();
        waiter.join();
        return 70;
    }
    fixture::main_deadline = fixture::now() + INT64_C(150000000);
    int status = 0;
    const auto reaped = maplesu::deadline::wait_child(child, &status);
    const int wait_error = reaped < 0 ? errno : 0;
    const bool child_timeout = reaped < 0 && wait_error == ETIMEDOUT;
    bool cleanup_complete = reaped == child;
    if (child_timeout) {
        kill(child, SIGKILL);
        cleanup_complete = waitpid(child, &status, 0) == child;
    }
    waiter.join();
    const bool passed = reaped == child && WIFEXITED(status) && !WEXITSTATUS(status) &&
        !fixture::held_error.load() && cleanup_complete;
    std::printf("waitKind=%s internalNativeLockHeld=%d childReturned=%d childTimeout=%d waitError=%d cleanupComplete=%d passed=%d\n",
        fixture::wait_kind == 1 ? "libcxx-internal-mutex" : "native-monotonic-clocklock",
        fixture::wait_kind == 1, reaped == child, child_timeout, wait_error, cleanup_complete, passed);
    return passed ? 0 : 1;
}
