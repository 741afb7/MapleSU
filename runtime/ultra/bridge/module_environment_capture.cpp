#include "module_environment_capture.h"
#include "../../maplesu-sdk/sdk/include/maplesu_module_environment_private.h"
#include "../../maplesu-sdk/sdk/include/maplesu_storage_worker_private.h"
#include "maplesu_sdk/maplesu_installer.h"
#include "../../src/module_task_environment.h"
#include <poll.h>
#include <pthread.h>
#include <sys/wait.h>
#include <cstdint>
#include <csignal>
#include <ctime>
#include <new>

namespace maplesu {
namespace {
struct Frame { int64_t error = 0; char facts[1024]{}; };
// The capture child runs root-side work that can wedge; neither side may block
// forever. Receiving is bounded by a deadline, and reaping is bounded too, so a
// hung child costs one ETIMEDOUT instead of a permanently stuck JNI thread.
constexpr int kReceiveTimeoutMs = 30000;
constexpr int kReapGraceMs = 2000;
int64_t now_ms() {
    timespec now{};
    return clock_gettime(CLOCK_MONOTONIC, &now) == 0
        ? static_cast<int64_t>(now.tv_sec) * 1000 + now.tv_nsec / 1000000 : 0;
}
bool transfer(int fd, void* bytes, size_t size, bool sending) {
    char* cursor = static_cast<char*>(bytes);
    const int64_t deadline = now_ms() + kReceiveTimeoutMs;
    while (size) {
        if (!sending) {
            const int64_t remaining = deadline - now_ms();
            if (remaining <= 0) { errno = ETIMEDOUT; return false; }
            pollfd ready{fd, POLLIN, 0};
            const int polled = poll(&ready, 1, static_cast<int>(remaining));
            if (polled < 0 && errno == EINTR) continue;
            if (polled == 0) { errno = ETIMEDOUT; return false; }
            if (polled < 0) return false;
        }
        const ssize_t count = sending ? write(fd, cursor, size) : read(fd, cursor, size);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) { if (!count) errno = EPIPE; return false; }
        cursor += count; size -= static_cast<size_t>(count);
    }
    return true;
}
// 1 = reaped, 0 = still running at the deadline, negative = -errno of the
// wait error (ECHILD: no longer ours to wait for, so the pid must never be
// signalled again -- it may already have been reused). The errno is kept so
// callers report the real wait failure instead of a fabricated ETIMEDOUT;
// ETIMEDOUT is reserved for an actually expired grace period.
int reap_bounded(pid_t child, int& status, int timeout_ms) {
    const int64_t deadline = now_ms() + timeout_ms;
    for (;;) {
        const pid_t waited = waitpid(child, &status, WNOHANG);
        if (waited == child) return 1;
        if (waited < 0 && errno != EINTR) return errno ? -errno : -EIO;
        if (now_ms() >= deadline) return 0;
        poll(nullptr, 0, 10);
    }
}
// Owned reaper: a child still running after the grace (kill() refused, or
// uninterruptible sleep) is handed to a detached thread whose only job is the
// blocking waitpid for that one pid, so its eventual exit is collected and
// the pid cannot be reused until it is -- without blocking this caller. A
// child that never dies costs one parked thread; if the thread cannot be
// created the child is left as before rather than hanging the caller.
void* reaper_main(void* arg) {
    const pid_t child = static_cast<pid_t>(reinterpret_cast<intptr_t>(arg));
    int status = 0;
    while (waitpid(child, &status, 0) < 0 && errno == EINTR) {
    }
    return nullptr;
}
void hand_to_reaper(pid_t child) {
    pthread_t thread;
    pthread_attr_t attr;
    if (pthread_attr_init(&attr) != 0) return;
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_create(&thread, &attr, reaper_main,
                   reinterpret_cast<void*>(static_cast<intptr_t>(child)));
    pthread_attr_destroy(&attr);
}
}
KModErr capture_module_environment(std::vector<std::string>& out) {
    out.clear();
    RETURN_IF_ERROR(kernel_module::maplesu_request_worker_admission());
    const auto selected = kernel_module::maplesu_request_auth_mode(kernel_module::maplesu_request_auth_state());
    int pipe[2];
    if (pipe2(pipe, O_CLOEXEC)) return static_cast<KModErr>(-errno);
    const pid_t child = fork();
    if (child < 0) { const int error = errno; close(pipe[0]); close(pipe[1]); return static_cast<KModErr>(-error); }
    if (!child) {
        close(pipe[0]); signal(SIGPIPE, SIG_IGN);
        Frame frame;
        try {
            KModErr error = kernel_module::maplesu_request_set_auth_mode(selected);
            storage::WorkerScope worker;
            if (is_ok(error)) error = worker.root();
            module_environment::Environment environment;
            if (is_ok(error)) {
                const auto version = sdk::get_sdk_version();
                error = module_environment::capture(version.major, version.minor, version.patch, nullptr, environment);
            }
            if (is_ok(error)) {
                size_t used = 0;
                for (char* const* fact = environment.data(); *fact; ++fact) {
                    const size_t size = std::strlen(*fact);
                    if (used + size + 1 >= sizeof(frame.facts)) { error = static_cast<KModErr>(-E2BIG); break; }
                    std::memcpy(frame.facts + used, *fact, size); used += size;
                    frame.facts[used++] = '\n';
                }
            }
            const auto closed = worker.close_checked();
            if (is_ok(error)) error = closed;
            frame.error = static_cast<int64_t>(error);
        } catch (const std::bad_alloc&) { frame.error = static_cast<int64_t>(KModErr::ERR_NO_MEM); }
          catch (...) { frame.error = static_cast<int64_t>(KModErr::ERR_MODULE_TEST_CHANNEL); }
        const bool sent = transfer(pipe[1], &frame, sizeof(frame), true);
        close(pipe[1]); _exit(sent ? 0 : 1);
    }
    close(pipe[1]);
    Frame frame;
    const bool received = transfer(pipe[0], &frame, sizeof(frame), false);
    const int io_error = received ? 0 : (errno ? errno : EPIPE);
    close(pipe[0]);
    int status = 0;
    const int first = reap_bounded(child, status, kReapGraceMs);
    if (first == 0) {
        // Still running (not ECHILD): only then may the pid be signalled.
        kill(child, SIGKILL);
        const int second = reap_bounded(child, status, kReapGraceMs);
        if (second == 0) {
            // Grace expired with the child still alive: the owned reaper
            // keeps cleanup ownership, and ETIMEDOUT is the honest code.
            hand_to_reaper(child);
            return static_cast<KModErr>(-ETIMEDOUT);
        }
        // A wait error (second < 0, already -errno) is not a timeout, and
        // the pid must not be handed to the reaper: it is no longer ours.
        if (second < 0) return static_cast<KModErr>(second);
    } else if (first < 0) {
        return static_cast<KModErr>(first);
    }
    if (!received) return static_cast<KModErr>(-io_error);
    if (!WIFEXITED(status) || WEXITSTATUS(status)) return KModErr::ERR_READ_CHILD_ERRCODE;
    if (frame.error) return static_cast<KModErr>(frame.error);
    if (!std::memchr(frame.facts, 0, sizeof(frame.facts))) return static_cast<KModErr>(-EPROTO);
    const std::string facts(frame.facts);
    std::vector<std::string> parsed;
    for (size_t start = 0; start < facts.size();) {
        const auto end = facts.find('\n', start);
        if (end == std::string::npos) return static_cast<KModErr>(-EPROTO);
        parsed.emplace_back(facts.substr(start, end - start)); start = end + 1;
    }
    module_task::Environment checked;
    if (checked.build(nullptr, parsed)) return static_cast<KModErr>(-EPROTO);
    out.swap(parsed);
    return KModErr::OK;
}
} // namespace maplesu
