#include "../ultra/bridge/sdk_call_scope.cpp"
#include <condition_variable>
#include <cstdio>
#include <mutex>
#include <thread>

extern "C" int helper_close_seam(int fd);
// Keep the existing actual producer/consumer and its explicit source fixtures.
// Only its close call site gains an event seam; it still calls the real wrapper.
#define close helper_close_seam
#define __wrap_pipe2 unused_transport_pipe2
#define main transport_fixture_main
#include "ultra_helper_readback_transport_test.cpp"
#undef main
#undef __wrap_pipe2
#undef close

namespace {
thread_local int64_t operation_deadline = 0;
unsigned parent_pipe_closes = 0, contended_close = 0;
int close_result = 0, close_error = 0;
}
extern "C" int64_t maplesu_request_operation_deadline_nanos() noexcept {
    return operation_deadline;
}
extern "C" int64_t maplesu_request_set_operation_deadline_nanos(int64_t value) noexcept {
    const auto previous = operation_deadline;
    operation_deadline = value;
    return previous;
}
extern "C" int helper_close_seam(int fd) {
    struct stat metadata{};
    if (getpid() != fixture::parent || fstat(fd, &metadata) || !S_ISFIFO(metadata.st_mode) ||
        ++parent_pipe_closes != contended_close) return __wrap_close(fd);
    std::mutex event_mutex;
    std::condition_variable changed;
    bool held = false, release = false;
    std::thread contender([&] {
        std::unique_lock registry(query_pipes().mutex);
        std::unique_lock event(event_mutex);
        held = true;
        changed.notify_all();
        // Keep the lock through an immediate close verdict. A close that waits
        // for this same live operation is released well before its deadline.
        changed.wait_for(event, std::chrono::milliseconds(100), [&] { return release; });
    });
    {
        std::unique_lock event(event_mutex);
        changed.wait(event, [&] { return held; });
    }
    close_result = __wrap_close(fd);
    close_error = errno;
    {
        std::lock_guard event(event_mutex);
        release = true;
        changed.notify_all();
    }
    contender.join();
    errno = close_error;
    return close_result;
}
int main(int argc, char** argv) {
    if (argc != 2 || (argv[1][0] != '1' && argv[1][0] != '2') || argv[1][1]) return 64;
    contended_close = unsigned(argv[1][0] - '0');
    timespec now{};
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return 70;
    operation_deadline = int64_t(now.tv_sec) * INT64_C(1000000000) + now.tv_nsec + INT64_C(2000000000);
    maplesu::SdkCallScope scope("read_installed_helper");
    if (!scope.acquired()) return 71;
    char success_case[] = "0";
    char* arguments[]{argv[0], success_case};
    const int result = transport_fixture_main(2, arguments);
    CHECK(parent_pipe_closes == 2 && close_result == 0);
    const auto completion = scope.finalize();
    CHECK(!completion.process_error && !completion.cleanup_error && !completion.pending_fds &&
        !completion.cleanup_pending && !completion.admission_release_pending);
    std::printf("contendedEnd=%u closeResult=%d closeError=%d pendingFds=%u failures=%u\n",
        contended_close, close_result, close_error, completion.pending_fds, fixture::failures);
    return result || fixture::failures ? 1 : 0;
}
