// Shared credential/session seams are followed by the complete selected m060 TU.
// EXACT_ROOT_FIXTURE_PREFIX

#include "maplesu_deadline_private.h"
#include <csignal>
#include <time.h>
namespace {
unsigned checks, failures;
int64_t monotonic_now() {
    timespec value{};
    clock_gettime(CLOCK_MONOTONIC, &value);
    return int64_t(value.tv_sec) * 1000000000 + value.tv_nsec;
}
void check(bool result, const char* label, int64_t elapsed = 0, int error = 0) {
    ++checks;
    if (!result) ++failures;
    std::printf("%s %s elapsed_us=%lld errno=%d\n", result ? "PASS" : "FAIL", label,
        static_cast<long long>(elapsed / 1000), error);
}
void prepare() {
    if (seteuid(0)) _exit(82);
    std::memset(fixture::shared, 0, sizeof(*fixture::shared));
    fixture::root_case = fixture::Root::Success;
    fixture::managed = true;
    fixture::auth_state = 1;
    fixture::root_report = {};
    fixture::current_reply = {};
    maplesu_request_set_operation_deadline_nanos(0);
    if (seteuid(10498)) _exit(83);
}
void complete_command() {
    prepare();
    maplesu_request_set_operation_deadline_nanos(monotonic_now() + 500000000);
    std::string output = "unchanged";
    const auto error = maplesu::sdk::run_root_cmd("printf complete", output);
    const auto result = maplesu::sdk::current_root_command_result();
    maplesu_request_set_operation_deadline_nanos(0);
    check(error == KModErr::OK && output == "complete" && result.receipt_complete &&
        result.root_report_received && result.root_transition.credentials_committed &&
        result.shell_close_attempted && result.shell_status == 0 && result.owner_close.completed &&
        result.child_status_valid, "real m060 bounded success keeps Root/shell/CLOSE receipts");
}
void stalled_command() {
    prepare();
    maplesu_request_set_operation_deadline_nanos(monotonic_now() + 25000000);
    std::string output = "unchanged";
    const auto start = monotonic_now();
    errno = 0;
    const auto error = maplesu::sdk::run_root_cmd("sleep 0.16; printf late", output);
    const auto elapsed = monotonic_now() - start;
    const int system_error = errno;
    const auto result = maplesu::sdk::current_root_command_result();
    maplesu_request_set_operation_deadline_nanos(0);
    check(is_failed(error) && result.system_error == ETIMEDOUT && elapsed < 100000000 &&
        output == "unchanged" && !result.receipt_complete && !result.root_report_received,
        "real m060 stalled command remains unconfirmed within shared budget", elapsed, system_error);
}
void pipeline_cleanup() {
    if(seteuid(0))_exit(85);
    for(const char* path:{"/work/p1-root","/work/p1-left","/work/p1-right"})std::remove(path);
    prepare();
    const auto start=monotonic_now();
    maplesu_request_set_operation_deadline_nanos(start+100000000);
    std::string output="unchanged";
    const auto error=maplesu::sdk::run_root_cmd("echo $$ >/work/p1-root; sh -c 'sleep 5 & echo \"$$ $!\" >/work/p1-left; wait' | sh -c 'cat & echo \"$$ $!\" >/work/p1-right; wait'",output);
    const auto elapsed=monotonic_now()-start;
    maplesu_request_set_operation_deadline_nanos(0);
    check(is_failed(error)&&elapsed<200000000,"pipeline frontend uses original deadline",elapsed);
    std::vector<pid_t> descendants;
    for(const char* path:{"/work/p1-root","/work/p1-left","/work/p1-right"}){
        FILE* stream=std::fopen(path,"r");long pid;
        if(stream){while(std::fscanf(stream,"%ld",&pid)==1)descendants.push_back(static_cast<pid_t>(pid));std::fclose(stream);}
    }
    bool worker_reaped=false,all_gone=false;
    for(unsigned attempt=0;attempt<1000;++attempt){
        siginfo_t info{};errno=0;
        worker_reaped=waitid(P_PID,fixture::shared->root_pid,&info,WEXITED|WNOHANG|WNOWAIT)<0&&errno==ECHILD;
        all_gone=descendants.size()==5;
        for(const auto pid:descendants)if(kill(pid,0)==0||errno!=ESRCH)all_gone=false;
        if(worker_reaped&&all_gone)break;
        timespec tick{0,1000000};nanosleep(&tick,nullptr);
    }
    check(worker_reaped,"production parent finally reaps root worker without fixture wait");
    check(all_gone,"root worker kills and reaps real shell pipeline descendants");
    if(seteuid(0))_exit(86);
    if(!all_gone){if(!descendants.empty())kill(-descendants.front(),SIGKILL);for(auto pid:descendants)kill(pid,SIGKILL);}
    if(!worker_reaped){int status;kill(fixture::shared->root_pid,SIGKILL);while(waitpid(fixture::shared->root_pid,&status,0)<0&&errno==EINTR){}}
}

void completed_receipt_stalled_exit() {
    using namespace maplesu::sdk;
    prepare();
    maplesu_request_set_operation_deadline_nanos(monotonic_now() + 25000000);
    maplesu::process::ChildOwner owner;
    if (!owner.prepare()) _exit(87);
    fork_pipe_info info;
    if (fork_pipe_child_process(info)) {
        RootCommandResult result;
        result.phase = RootCommandPhase::Complete;
        result.root_attempted = result.root_returned = result.root_report_received = true;
        result.root_process = getpid();
        result.root_transition.phase = "complete";
        result.root_transition.owner_mode = result.root_transition.credentials_managed = true;
        result.root_transition.credentials_attempted = result.root_transition.credentials_committed = true;
        result.root_transition.credentials = {0, MAPLESU_EFFECT_COMMITTED, 0, 0, MAPLESU_REQUEST_CRED_ROOT, true};
        result.root_transition.task_state_attempted = result.root_transition.environment_completed = true;
        result.root_transition.task_state = {0, MAPLESU_EFFECT_TASK_STATE_COMPLETED, 0, 0, MAPLESU_REQUEST_TASK_STATE, true};
        result.shell_close_attempted = result.owner_close_attempted = true;
        result.shell_status = 0;
        result.owner_close = {0, MAPLESU_EFFECT_SESSION_CLOSED, 0, 0, MAPLESU_REQUEST_SESSION_CLOSE, true};
        const std::string output = "committed";
        if (!send_command_result(info, result, &output)) _exit(84);
        timespec delay{0, 160000000};
        while (nanosleep(&delay, &delay) < 0 && errno == EINTR) {}
        _exit(0);
    }
    owner.bind(info.child_pid);
    RootCommandResult result;
    std::string output;
    const auto start = monotonic_now();
    receive_command_result(info, result, &output, 0, &owner);
    const auto elapsed = monotonic_now() - start;
    maplesu_request_set_operation_deadline_nanos(0);
    check(is_failed(result.error) && result.transport_phase == RootCommandPhase::Wait &&
        result.transport_error == ETIMEDOUT && result.receipt_complete &&
        result.root_report_received && result.root_transition.credentials_committed &&
        result.root_transition.credentials.completed &&
        (result.root_transition.credentials.effects & MAPLESU_EFFECT_COMMITTED) &&
        result.owner_close.completed && output == "committed" && elapsed < 100000000,
        "real m060 wait timeout retains received committed facts and output", elapsed, result.transport_error);
    bool owned_reap = false;
    for (unsigned attempt = 0; attempt < 1000; ++attempt) {
        siginfo_t info_status{};
        if (waitid(P_PID, info.child_pid, &info_status, WEXITED | WNOHANG | WNOWAIT) < 0 && errno == ECHILD) {
            owned_reap = true; break;
        }
        const timespec tick{0, 1000000}; nanosleep(&tick, nullptr);
    }
    check(owned_reap, "received facts do not transfer final worker reap to the test");
    if (!owned_reap) {
        kill(info.child_pid, SIGKILL);
        int status; while (waitpid(info.child_pid, &status, 0) < 0 && errno == EINTR) {}
    }
}
#ifndef MAPLESU_DEADLINE_BASELINE
void explicit_shell_wait() {
    prepare();
    maplesu_request_set_operation_deadline_nanos(monotonic_now() + 25000000);
    int output = -1;
    pid_t child = -1;
    const auto start = monotonic_now();
    const bool started = maplesu::sdk::open_deadline_shell("sleep 0.16", output, child);
    int error = 0;
    const int status = started ? maplesu::sdk::close_deadline_shell(output, child, error) : -1;
    const auto elapsed = monotonic_now() - start;
    maplesu_request_set_operation_deadline_nanos(0);
    check(started && output == -1 && child > 0 && error == ETIMEDOUT &&
        (status == -1 || WIFSIGNALED(status)) && elapsed < 100000000,
        "real m060 shell cleanup keeps PID and shares original deadline", elapsed, error);
    if (status == -1 && child > 0) {
        int reaped;
        while (waitpid(child, &reaped, 0) < 0 && errno == EINTR) {}
    }
}
#endif
}
int main() {
    signal(SIGPIPE, SIG_IGN);
    fixture::shared = static_cast<fixture::Shared*>(mmap(nullptr, sizeof(fixture::Shared),
        PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0));
    if (fixture::shared == MAP_FAILED || geteuid() != 0) return 80;
    complete_command();
    stalled_command();
    pipeline_cleanup();
    completed_receipt_stalled_exit();
#ifndef MAPLESU_DEADLINE_BASELINE
    explicit_shell_wait();
#endif
    if (seteuid(0)) return 81;
    munmap(fixture::shared, sizeof(fixture::Shared));
    std::printf("sdk Root deadline checks=%u failures=%u\n", checks, failures);
    return failures ? 1 : 0;
}
