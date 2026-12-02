#include "private/bootstrap_runtime.h"
#include "../../../src/maplesu/module/runtime.h"
#include "worker_boundary.h"
#include <algorithm>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace {
unsigned checks, selinux_calls, policy_calls, batch_calls;
int policy_result;
std::string failure, allocation_boot;
std::vector<std::string> stages, logs;
KModErr selinux_result = KModErr::ERR_MODULE_TEST_CHANNEL;
maplesu::sdk::InstallMode mode_seen;
maplesu::sdk::ExploitMethod exploit_seen;
void check(bool result, const char* name) {
    ++checks;
    if (!result) { std::cerr << "FAIL " << name << '\n'; std::exit(1); }
}
KModErr step(const char* name) {
    stages.emplace_back(name);
    if (failure == name) { errno = EIO; return KModErr::ERR_MODULE_STORAGE_READ; }
    return KModErr::OK;
}
bool called(const char* name) {
    return std::find(stages.begin(), stages.end(), name) != stages.end();
}
}
extern "C" void __set_current_module_id32_1b0494ae8a788541db46b82cc1f0577c(const char*) {}
extern "C" int maplesu_environment_identity_start() { return static_cast<int>(step("identity")); }
extern "C" KModErr maplesu_prepare_su_exec_directory(const char*) { return step("executable"); }
extern "C" int maplesu_environment_policy_load() {
    ++policy_calls;
    stages.emplace_back("policy");
    if (kernel_module::maplesu_request_helper_mode())
        check(!boot_fixture::session_active(), "restricted helper session retires before independent policy SDK entry");
    return policy_result;
}
void helper_log(helper_context*, const char* message) { logs.emplace_back(message); }
void helper_log_error(helper_context*, const char* message, helper_i64) { logs.emplace_back(message); }
void helper_log_pair(helper_context*, const char* message, const char*) { logs.emplace_back(message); }
namespace kernel_module {
KModErr read_string_disk_storage(const char*, std::string& out) {
    out = allocation_boot;
    return out.empty() ? KModErr::ERR_MODULE_STORAGE_NOT_FOUND : KModErr::OK;
}
KModErr write_string_disk_storage(const char*, const char* boot) { allocation_boot = boot; return KModErr::OK; }
}
namespace maplesu::allocation_history {
KModErr reset_idle_memory() { return step("reset-idle"); }
KModErr reset_hook_flags() { return step("reset-hook"); }
}
namespace maplesu::storage {
KModErr current_system_directory(std::string& out) {
    StorageContext context;
    RETURN_IF_ERROR(current_context(context));
    out = std::string("/data/") + context.locator.system_component + "/";
    return KModErr::OK;
}
}
namespace default_modules {
class module_bypass_mtk_mkp { public: static KModErr init(); };
class module_bypass_oplus_secure_guard { public: static KModErr init(); };
class module_bypass_oplus_inte { public: static KModErr init(); };
KModErr module_bypass_mtk_mkp::init() { return step("mtk"); }
KModErr module_bypass_oplus_secure_guard::init() { return step("oplus-guard"); }
KModErr module_bypass_oplus_inte::init() { return step("oplus-inte"); }
namespace module_root {
KModErr init_anti_detect_root_env(const std::vector<std::string>&, bool) { return step("root-environment"); }
}
namespace module_su_redirect { KModErr init(const char*, bool) { return step("su"); } }
namespace module_proc_bootconfig { KModErr init() { return step("bootconfig"); } }
namespace module_proc_cmdline { KModErr init() { return step("cmdline"); } }
namespace module_selinux {
KModErr init(maplesu::sdk::InstallMode mode, maplesu::sdk::ExploitMethod exploit) {
    ++selinux_calls;
    mode_seen = mode;
    exploit_seen = exploit;
    errno = ENOENT;
    return selinux_result;
}
}
namespace module_tombstone_purge { KModErr init(bool, bool) { return step("tombstone"); } }
}
namespace maplesu::module_runtime {
BatchResult run_boot_batch(const module::SdkVersion&, std::vector<Record>&) { ++batch_calls; return {}; }
}
int main() {
    using kernel_module::RequestAuthMode;
    helper_context context{};
    std::strcpy(context.env_dir, "/data/fedcba9876543210");
    std::strcpy(context.boot_id, "12345678-1234-1234-1234-123456789abc");
    std::filesystem::create_directories(context.env_dir);
    std::ofstream(std::string(context.env_dir) + "/install.mode") << "hotload";
    std::ofstream(std::string(context.env_dir) + "/install_config.exploit") << "cve2026_43499";
    auto run = [&](RequestAuthMode mode) {
        boot_fixture::reset();
        stages.clear(); logs.clear(); allocation_boot.clear();
        selinux_calls = policy_calls = batch_calls = 0;
        context.policy_ready = 0; context.policy_error = 0;
        std::optional<maplesu::storage::WorkerScope> worker;
        check(is_ok(maplesu::bootstrap::select_worker(context, worker, mode)), "worker opens in selected identity");
        const auto result = maplesu::bootstrap::initialize(context, worker);
        const int operation_errno = errno;
        check(worker && is_ok(worker->close_checked()), "last worker closes after real bootstrap");
        worker.reset();
        errno = operation_errno;
        return result;
    };
    const auto native_result = run(RequestAuthMode::EarlyHelper);
    std::cout << "default helper result=" << static_cast<int64_t>(native_result) << " errno=" << errno
              << " selinuxCalls=" << selinux_calls << " policyCalls=" << policy_calls
              << " batchCalls=" << batch_calls << std::endl;
    check(is_ok(native_result), "default native SU completes without legacy SELinux compatibility");
    check(selinux_calls == 0 && policy_calls == 1 && batch_calls == 1,
          "default entry runs real policy flow and module batch without legacy compatibility");
    check(called("su") && called("root-environment") && called("identity"), "native core effects still execute");
    check(std::find(logs.begin(), logs.end(), "selinux-native rc=") == logs.end(), "skipped compatibility has no fabricated success receipt");
    policy_result = 7;
    check(is_ok(run(RequestAuthMode::EarlyHelper)) && selinux_calls == 0 && policy_calls == 1 && batch_calls == 0,
          "actual policy failure gates modules while retaining native SU core");
    check(context.capability_stage == 'P' && context.capability_error == 7 && context.policy_error == 7,
          "original policy error remains in capability readback");
    policy_result = 0;
    failure = "su";
    check(run(RequestAuthMode::EarlyHelper) == KModErr::ERR_MODULE_STORAGE_READ && errno == EIO,
          "native SU failure and errno still propagate");
    check(policy_calls == 0 && batch_calls == 0 && selinux_calls == 0, "native failure stops later stages");
    failure.clear();
    check(run(RequestAuthMode::ManagerOwner) == KModErr::ERR_MODULE_TEST_CHANNEL && errno == ENOENT,
          "non-helper compatibility retains the actual missing-symbol failure");
    check(selinux_calls == 1 && policy_calls == 1 && batch_calls == 0,
          "non-helper path still calls compatibility and stops modules on its failure");
    check(mode_seen == maplesu::sdk::InstallMode::HotLoad && exploit_seen == maplesu::sdk::ExploitMethod::CVE2026_43499,
          "explicit compatibility receives real installation arguments");
    selinux_result = KModErr::OK;
    check(is_ok(run(RequestAuthMode::ManagerOwner)) && selinux_calls == 1 && batch_calls == 1,
          "successful non-helper compatibility continues modules");
    boot_fixture::reset("policy-close");
    stages.clear(); logs.clear(); allocation_boot.clear();
    selinux_calls = policy_calls = batch_calls = 0;
    context.policy_ready = 0; context.policy_error = 0;
    std::optional<maplesu::storage::WorkerScope> failed_worker;
    check(is_ok(maplesu::bootstrap::select_worker(context, failed_worker, RequestAuthMode::EarlyHelper)),
          "close-failure setup selects original helper");
    const auto closed_result = maplesu::bootstrap::initialize(context, failed_worker);
    check(closed_result == KModErr::ERR_MODULE_STORAGE_WRITE && errno == EIO,
          "policy boundary close error and errno propagate intact");
    check(!failed_worker && policy_calls == 0 && batch_calls == 0 && !called("identity"),
          "uncertain policy-boundary retirement stops without reopening or policy replay");
    std::cout << "PASS default native core " << checks << " assertions; real policy and WorkerScope, explicit native boundaries\n";
}
