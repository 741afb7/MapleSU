// Exercise the complete production capture entry. Only SDK/kernel/OS seams are fixtures.
#include <atomic>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <mutex>
#include <new>
#include <optional>
#include <poll.h>
#include <pthread.h>
#include <stdexcept>
#include <string>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>
#include <vector>

enum class KModErr : int64_t { OK = 0, ERR_MODULE_ROOT_KEY = -19997,
    ERR_MODULE_PARAM = -19996, ERR_NO_MEM = -19995, ERR_MODULE_TEST_CHANNEL = -19994,
    ERR_READ_CHILD_ERRCODE = -19993 };
bool is_ok(KModErr error) { return error == KModErr::OK; }
bool is_failed(KModErr error) { return !is_ok(error); }
#define RETURN_IF_ERROR(expression) do { const auto error_ = (expression); if (is_failed(error_)) return error_; } while (0)

static std::string scenario, directory;
static pid_t caller_pid, root_pid;
static unsigned closes;
static bool storage_active;
static void require(bool value, const char* message) { if (!value) throw std::runtime_error(message); }

namespace kernel_module {
enum class RequestAuthMode { ManagerOwner, Helper };
static RequestAuthMode selected = RequestAuthMode::ManagerOwner;
struct CleanupReceiptScope { ~CleanupReceiptScope() {} };
struct RequestOwnerLifetimeToken {};
struct RequestOwnerBinding { unsigned actual_uid = 0; };
struct RequestDeploymentNamespace { struct { char name[16]; } record{}; RequestOwnerBinding binding; };
uint64_t maplesu_request_auth_state() { return 1; }
RequestAuthMode maplesu_request_auth_mode(uint64_t) { return selected; }
KModErr maplesu_request_set_auth_mode(RequestAuthMode mode) {
    require(getpid() != caller_pid, "auth mode must be selected in the child");
    selected = mode;
    return scenario == "auth-error" ? static_cast<KModErr>(-EPERM) : KModErr::OK;
}
bool maplesu_request_auth_authenticated(uint64_t) { return true; }
bool maplesu_request_auth_usable(uint64_t) { return true; }
bool maplesu_request_auth_legacy(uint64_t) { return false; }
bool maplesu_request_auth_helper(uint64_t) { return selected == RequestAuthMode::Helper; }
bool maplesu_request_owner_lifetime_capture(RequestOwnerLifetimeToken&) { return false; }
KModErr maplesu_request_helper_open() { return KModErr::OK; }
KModErr maplesu_request_owner_close() {
    ++closes;
    return closes == 2 && (scenario == "cleanup-error" || scenario == "primary-cleanup-error")
        ? static_cast<KModErr>(-EIO) : KModErr::OK;
}
KModErr maplesu_request_owner_deployment(RequestDeploymentNamespace& out) {
    require(root_pid == getpid() && root_pid != caller_pid, "fresh child root session required");
    std::memcpy(out.record.name, "0123456789abcdef", 16);
    return KModErr::OK;
}
bool maplesu_request_owner_binding_matches(const RequestOwnerBinding&) { return true; }
KModErr maplesu_request_worker_admission() {
    return scenario == "admission-error" ? static_cast<KModErr>(-EACCES) : KModErr::OK;
}
}
namespace default_modules::module_root {
KModErr set_current_root(bool) {
    require(getpid() != caller_pid && closes == 1, "child must establish its own worker session");
    root_pid = getpid();
    return scenario == "root-error" ? static_cast<KModErr>(-EACCES) : KModErr::OK;
}
}
namespace maplesu::storage {
struct StorageLocator { char kernel_component[16]{}, system_component[17]{}; };
class StorageScope {
public:
    StorageScope(const StorageLocator&, const char*) { storage_active = true; }
    ~StorageScope() { storage_active = false; }
    KModErr error() { return KModErr::OK; }
    KModErr select_module(const char*) { return KModErr::OK; }
};
KModErr current_kernel_directory(std::string& out) {
    require(storage_active && root_pid == getpid() && getpid() != caller_pid,
        "first storage path must resolve through the child's worker scope");
    out = directory;
    return KModErr::OK;
}
}
namespace maplesu::sdk {
struct Version { uint32_t major = 5, minor = 2, patch = 0; };
Version get_sdk_version() { return {}; }
}

// Keep the actual WorkerScope, storage-file capture and final environment parser.
#include "worker.inc"
static long no_kernel_probe(long, ...) { errno = ENOSYS; return -1; }
#define syscall no_kernel_probe
#include "environment.inc"
#undef syscall
#include "task_environment.inc"

static bool synthetic;
static int64_t ticks = 100;
static int forks, kills, wait_calls, create_calls, ready_polls;
static std::atomic<int> reapers{0}, reaped{0};
static std::atomic<bool> children_ready{false};
static std::mutex reaper_mutex;
static std::condition_variable reaper_changed;

static int test_pipe2(int pipe[2], int flags) {
    if (scenario == "pipe-error") { errno = EMFILE; return -1; }
    return pipe2(pipe, flags);
}
static pid_t test_fork() {
    ++forks;
    if (scenario == "fork-error") { errno = EAGAIN; return -1; }
    return synthetic ? 20000 + forks : fork();
}
static int test_clock_gettime(clockid_t clock, timespec* out) {
    if (!synthetic) return clock_gettime(clock, out);
    out->tv_sec = ticks / 1000; out->tv_nsec = (ticks % 1000) * 1000000;
    return 0;
}
static int test_poll(pollfd* fds, nfds_t count, int timeout) {
    if (!synthetic) {
        if (scenario == "receive-eintr" && ++ready_polls == 1) { errno = EINTR; return -1; }
        return poll(fds, count, timeout);
    }
    if (count && (scenario == "bad-frame" || scenario == "frame-error" || scenario == "child-exit")) return 1;
    ticks += timeout;
    return 0;
}
static ssize_t test_read(int fd, void* out, size_t bytes) {
    if (!synthetic) return read(fd, out, bytes);
    std::memset(out, scenario == "bad-frame" ? 'a' : 0, bytes);
    if (scenario == "bad-frame") { const int64_t error = 0; std::memcpy(out, &error, sizeof(error)); }
    if (scenario == "frame-error") {
        const int64_t error = -EACCES;
        std::memcpy(out, &error, sizeof(error));
    }
    return static_cast<ssize_t>(bytes);
}
static pid_t test_waitpid(pid_t child, int* status, int flags) {
    if (!synthetic) {
        if (scenario == "wait-eintr" && ++wait_calls == 1) { errno = EINTR; return -1; }
        return waitpid(child, status, flags);
    }
    if (!flags) {
        std::unique_lock<std::mutex> lock(reaper_mutex);
        ++reapers;
        reaper_changed.wait(lock, [] { return children_ready.load(); });
        *status = 0;
        ++reaped;
        return child;
    }
    ++wait_calls;
    if (children_ready) { *status = 0; return child; }
    if (scenario == "wait-first-echild") { errno = ECHILD; return -1; }
    if (scenario == "wait-first-eio" && wait_calls == 1) { errno = EIO; return -1; }
    if (scenario == "wait-second-echild" && kills) { errno = ECHILD; return -1; }
    if (scenario == "wait-second-eio" && kills && create_calls == 0) { errno = EIO; return -1; }
    if (scenario == "receive-timeout-reaped" || scenario == "bad-frame" ||
        scenario == "frame-error" || scenario == "child-exit") {
        *status = scenario == "child-exit" ? 256 : 0;
        return child;
    }
    return 0;
}
static int test_kill(pid_t, int signal) {
    require(signal == SIGKILL, "unexpected signal");
    ++kills;
    if (scenario == "kill-error") { errno = EPERM; return -1; }
    return 0;
}
static int test_pthread_create(pthread_t* thread, const pthread_attr_t* attr,
        void* (*start)(void*), void* arg) {
    ++create_calls;
    return scenario == "budget-thread" ? pthread_create(thread, attr, start, arg) : EAGAIN;
}
#define pipe2 test_pipe2
#define fork test_fork
#define clock_gettime test_clock_gettime
#define poll test_poll
#define read test_read
#define waitpid test_waitpid
#define kill test_kill
#define pthread_create test_pthread_create
#include "capture.inc"
#undef pipe2
#undef fork
#undef clock_gettime
#undef poll
#undef read
#undef waitpid
#undef kill
#undef pthread_create

static int64_t capture(std::vector<std::string>& out) {
    return static_cast<int64_t>(maplesu::capture_module_environment(out));
}
static void budget(std::vector<std::string>& out, unsigned already_live = 0) {
    for (unsigned i = already_live; i < 4; ++i) {
        require(capture(out) == -ETIMEDOUT && out.empty(), "timeout lost its original failure");
    }
    require(forks == 4 && create_calls == 4, "live/deferred ownership was dropped");
    require(capture(out) == -EBUSY && forks == 4, "live/deferred budget must reject before fork");
    children_ready = true;
    reaper_changed.notify_all();
    if (scenario == "budget-thread") {
        const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(3);
        while (reaped != 4 && std::chrono::steady_clock::now() < until) std::this_thread::yield();
        require(reaped == 4, "owned reapers did not finish");
        // The public operation may race the reaper's final reservation release.
        int64_t result;
        do { result = capture(out); } while (result == -EBUSY && std::chrono::steady_clock::now() < until);
        require(result == -ETIMEDOUT, "reaped child did not restore capacity");
    } else {
        require(capture(out) == -ETIMEDOUT, "fallback collection did not restore capacity");
    }
    require(forks == 5, "capacity recovery replayed a child");
}

int main(int argc, char** argv) {
    try {
        require(argc == 3, "scenario and storage directory required");
        scenario = argv[1]; directory = argv[2]; caller_pid = getpid();
        require(getuid() == 0, "run the host fixture as root for the actual protected storage checks");
        synthetic = scenario == "pipe-error" || scenario == "fork-error" ||
            scenario == "receive-timeout-reaped" || scenario == "bad-frame" ||
            scenario == "frame-error" || scenario == "child-exit" ||
            scenario.rfind("wait-first-", 0) == 0 || scenario.rfind("wait-second-", 0) == 0 ||
            scenario.rfind("budget-", 0) == 0 || scenario == "kill-error";
        std::vector<std::string> out{"must be cleared"};
        if (scenario.rfind("budget-", 0) == 0) budget(out);
        else if (scenario == "wait-first-eio" || scenario == "wait-second-eio") {
            require(capture(out) == -EIO && out.empty(), "original wait errno was lost");
            budget(out, 1);
        } else {
            const int64_t result = capture(out);
            int64_t expected = 0;
            if (scenario == "admission-error" || scenario == "root-error" || scenario == "frame-error") expected = -EACCES;
            else if (scenario == "auth-error") expected = -EPERM;
            else if (scenario == "cleanup-error") expected = -EIO;
            else if (scenario == "capture-error" || scenario == "primary-cleanup-error") expected = -EINVAL;
            else if (scenario == "pipe-error") expected = -EMFILE;
            else if (scenario == "fork-error") expected = -EAGAIN;
            else if (scenario == "receive-timeout-reaped" || scenario == "kill-error") expected = -ETIMEDOUT;
            else if (scenario == "wait-first-echild" || scenario == "wait-second-echild") expected = -ECHILD;
            else if (scenario == "bad-frame") expected = -EPROTO;
            else if (scenario == "child-exit") expected = static_cast<int64_t>(KModErr::ERR_READ_CHILD_ERRCODE);
            require(result == expected, ("wrong result: " + std::to_string(result) + " expected " + std::to_string(expected)).c_str());
            if (!expected) {
                require(out.size() == (scenario == "hotload" ? 9U : 8U), "real child facts were lost");
                require(out.front() == "KSU=true", "invalid environment delivered");
                require(root_pid == 0 && !storage_active, "child worker leaked into parent");
            } else require(out.empty(), "failed capture published stale facts");
            if (scenario == "wait-first-echild") require(kills == 0 && create_calls == 0, "ECHILD pid signalled or retained");
            if (scenario == "wait-second-echild") require(kills == 1 && create_calls == 0, "second ECHILD retained a reused pid");
            if (scenario == "kill-error") require(create_calls == 1, "failed kill dropped cleanup ownership");
        }
        std::printf("PASS %s forks=%d kills=%d reaperAttempts=%d\n", scenario.c_str(), forks, kills, create_calls);
        return 0;
    } catch (const std::exception& error) {
        children_ready = true; reaper_changed.notify_all();
        std::fprintf(stderr, "FAIL %s: %s\n", scenario.c_str(), error.what());
        return 1;
    }
}
