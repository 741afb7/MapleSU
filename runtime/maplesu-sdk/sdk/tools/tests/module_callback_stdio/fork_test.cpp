#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <string>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "production_redirect.inc"

namespace {
struct LockedFile {
    FILE* file;
    int ready[2];
    int release[2];
};
void* hold_file(void* opaque) {
    auto& held = *static_cast<LockedFile*>(opaque);
    flockfile(held.file);
    const char marker = 'L';
    if (write(held.ready[1], &marker, 1) != 1) abort();
    char release;
    while (read(held.release[0], &release, 1) < 0 && errno == EINTR) {}
    funlockfile(held.file);
    return nullptr;
}
std::string read_all(int fd) {
    std::string output;
    char buffer[512];
    for (;;) {
        const auto count = read(fd, buffer, sizeof(buffer));
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) return output;
        output.append(buffer, static_cast<size_t>(count));
    }
}
long long monotonic_ms() {
    timespec now{};
    clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec * 1000LL + now.tv_nsec / 1000000;
}
struct Result {
    bool timed_out = false;
    bool exited = false;
    bool log_matches = false;
    bool stdout_restored = false;
    bool stderr_restored = false;
    int child_status = -1;
};
Result run(const std::string& root, const char* name, bool lock_file,
           bool redirect_before_fork, bool invalid_path) {
    const std::string path = root + "/" + name + ".log";
    const std::string target = invalid_path ? root + "/missing/target.log" : path;
    int output[2], error[2];
    if (pipe(output) || pipe(error)) abort();
    fflush(stdout);
    fflush(stderr);
    const int original_output = dup(STDOUT_FILENO), original_error = dup(STDERR_FILENO);
    if (original_output < 0 || original_error < 0 || dup2(output[1], STDOUT_FILENO) < 0 ||
        dup2(error[1], STDERR_FILENO) < 0) abort();
    close(output[1]);
    close(error[1]);
    auto& redirect = RedirectStdToFile::instance();
    if (redirect_before_fork && !redirect.redirect(target, RedirectStdToFile::OpenMode::Append)) abort();
    LockedFile held{};
    pthread_t thread{};
    if (lock_file) {
        held.file = tmpfile();
        if (!held.file || fputs("parent-only-buffered-data", held.file) < 0 ||
            pipe(held.ready) || pipe(held.release) ||
            pthread_create(&thread, nullptr, hold_file, &held)) abort();
        char marker;
        if (read(held.ready[0], &marker, 1) != 1 || marker != 'L') abort();
    }
    const pid_t child = fork();
    if (child < 0) abort();
    if (!child) {
        close(output[0]);
        close(error[0]);
        const bool started = redirect_before_fork ||
            redirect.redirect(target, RedirectStdToFile::OpenMode::Append);
        if (invalid_path) {
            if (started || redirect.redirected() || !redirect.restore()) _exit(11);
        } else {
            if (!started) _exit(12);
            fprintf(stdout, "callback-stdout");
            fprintf(stderr, "callback-stderr");
            if (!redirect.restore() || redirect.redirected() || !redirect.restore()) _exit(13);
        }
        const char restored_out[] = "restored-stdout";
        const char restored_err[] = "restored-stderr";
        if (write(STDOUT_FILENO, restored_out, sizeof(restored_out) - 1) != sizeof(restored_out) - 1 ||
            write(STDERR_FILENO, restored_err, sizeof(restored_err) - 1) != sizeof(restored_err) - 1) _exit(14);
        _exit(0);
    }
    Result result;
    int status = 0;
    const auto deadline = monotonic_ms() + 1200;
    while (waitpid(child, &status, WNOHANG) == 0) {
        if (monotonic_ms() >= deadline) {
            result.timed_out = true;
            // This child only touches fixture files and descriptors, never SDK business state.
            kill(child, SIGKILL);
            while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
            break;
        }
        usleep(1000);
    }
    if (lock_file) {
        const char release = 'R';
        if (write(held.release[1], &release, 1) != 1 || pthread_join(thread, nullptr)) abort();
        for (int fd : {held.ready[0], held.ready[1], held.release[0], held.release[1]}) close(fd);
        fclose(held.file);
    }
    if (redirect_before_fork && !redirect.restore()) abort();
    if (dup2(original_output, STDOUT_FILENO) < 0 || dup2(original_error, STDERR_FILENO) < 0) abort();
    close(original_output);
    close(original_error);
    result.stdout_restored = read_all(output[0]) == "restored-stdout";
    result.stderr_restored = read_all(error[0]) == "restored-stderr";
    close(output[0]);
    close(error[0]);
    result.exited = WIFEXITED(status);
    result.child_status = result.exited ? WEXITSTATUS(status) : -1;
    const int log = open(path.c_str(), O_RDONLY | O_CLOEXEC);
    const std::string text = log < 0 ? std::string{} : read_all(log);
    if (log >= 0) close(log);
    result.log_matches = invalid_path ? log < 0 :
        text.size() == strlen("callback-stdoutcallback-stderr") &&
        text.find("callback-stdout") != std::string::npos && text.find("callback-stderr") != std::string::npos;
    return result;
}
}

int main(int argc, char** argv) {
    if (argc != 2 || mkdir(argv[1], 0700)) return 2;
    struct Case { const char* name; bool lock_file, pre_redirect, invalid_path; };
    const Case cases[] = {{"normal", false, false, false}, {"construct-locked-unrelated", true, false, false},
                          {"restore-locked-unrelated", true, true, false}, {"open-failure-locked-unrelated", true, false, true}};
    bool passed = true;
    for (const auto& item : cases) {
        const auto result = run(argv[1], item.name, item.lock_file, item.pre_redirect, item.invalid_path);
        const bool ok = !result.timed_out && result.exited && !result.child_status &&
            result.log_matches && result.stdout_restored && result.stderr_restored;
        passed &= ok;
        printf("{\"case\":\"%s\",\"passed\":%s,\"timedOut\":%s,\"childStatus\":%d,"
               "\"logMatches\":%s,\"stdoutRestored\":%s,\"stderrRestored\":%s}\n", item.name,
               ok ? "true" : "false", result.timed_out ? "true" : "false", result.child_status,
               result.log_matches ? "true" : "false", result.stdout_restored ? "true" : "false",
               result.stderr_restored ? "true" : "false");
    }
    printf("{\"summary\":true,\"passed\":%s,\"cases\":4}\n", passed ? "true" : "false");
    return passed ? 0 : 1;
}
