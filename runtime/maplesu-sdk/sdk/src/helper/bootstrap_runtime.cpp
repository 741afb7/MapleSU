#include "private/bootstrap_runtime.h"
#include "helper_sdk_version.h"
#include "allocation_history_private.h"
#include "../maplesu/module/runtime.h"
#include "module_base_disk_storage.h"
#include "maplesu_storage_worker_private.h"
#include "../maplesu/install/installation_state.h"

#include <fstream>
#include <iterator>
#include <string>
#include <vector>
#include <unistd.h>

extern "C" void __set_current_module_id32_1b0494ae8a788541db46b82cc1f0577c(const char*);
extern "C" int maplesu_environment_identity_start();
extern "C" KModErr maplesu_prepare_su_exec_directory(const char*);

namespace default_modules {
class module_bypass_mtk_mkp { public: static KModErr init(); };
class module_bypass_oplus_secure_guard { public: static KModErr init(); };
class module_bypass_oplus_inte { public: static KModErr init(); };
namespace module_root {
KModErr set_current_root(bool);
KModErr init_anti_detect_root_env(const std::vector<std::string>&, bool);
}
namespace module_su_redirect { KModErr init(const char*, bool); KModErr add_su_allowlist(const char*); }
namespace module_proc_bootconfig { KModErr init(); }
namespace module_proc_cmdline { KModErr init(); }
namespace module_selinux { KModErr init(maplesu::sdk::InstallMode, maplesu::sdk::ExploitMethod); }
namespace module_tombstone_purge { KModErr init(bool, bool); }

KModErr reset_boot_allocation_state(const helper_context& context) {
    if (!helper_boot_id_valid(context.boot_id, helper_strlen(context.boot_id)))
        return KModErr::ERR_MODULE_BOOT_SESSION;
    constexpr const char* key = "maplesu_boot_allocation_session_v1";
    std::string previous;
    const auto read = kernel_module::read_string_disk_storage(key, previous);
    if (read != KModErr::OK && read != KModErr::ERR_MODULE_STORAGE_NOT_FOUND) return read;
    if (read == KModErr::OK && previous == context.boot_id) return KModErr::OK;
    // The helper holds its boot lock. Same-boot retries must retain allocation
    // cursors: resetting them can overwrite code/data still resident in kernel.
    RETURN_IF_ERROR(maplesu::allocation_history::reset_idle_memory());
    RETURN_IF_ERROR(maplesu::allocation_history::reset_hook_flags());
    return kernel_module::write_string_disk_storage(key, context.boot_id);
}
}

namespace maplesu::bootstrap {
namespace {
KModErr read_config(const helper_context& context, const char* name, std::string& text) {
    const std::string path = std::string(context.env_dir) + "/" + name;
    if (access(path.c_str(), F_OK) != 0) return KModErr::ERR_MODULE_FILE_NOT_EXIST;
    std::ifstream input(path, std::ios::binary);
    if (!input) return KModErr::ERR_MODULE_READ_FILE;
    text.assign(std::istreambuf_iterator<char>(input), {});
    return input.bad() ? KModErr::ERR_MODULE_READ_FILE : KModErr::OK;
}
KModErr stage(helper_context& context, const char* name, KModErr result) {
    install::state::ErrnoGuard restore;
    helper_log_error(&context, name, static_cast<int64_t>(result));
    return result;
}
void bind() {
    // SDK built-ins share the original m039 storage identity; helper metadata keeps its own ID.
    __set_current_module_id32_1b0494ae8a788541db46b82cc1f0577c("GEfQdKmhZSkuWJI2rs21JO39Xmp8XcZg");
}
}

module::SdkVersion sdk_version() {
    const auto version = MAPLESU_HELPER_SDK_VERSION;
    return {version.major, version.minor, version.patch};
}

KModErr select_worker(helper_context& context, std::optional<storage::WorkerScope>& worker,
                     kernel_module::RequestAuthMode mode) {
    if (worker) {
        const auto closed = worker->close_checked();
        worker.reset();
        if (is_failed(closed)) return closed;
    }
    if (mode == kernel_module::RequestAuthMode::ManagerOwner && (getuid() || geteuid()))
        return KModErr::ERR_MODULE_ROOT_KEY;
    RETURN_IF_ERROR(kernel_module::maplesu_request_set_auth_mode(mode));
    worker.emplace("GEfQdKmhZSkuWJI2rs21JO39Xmp8XcZg");
    RETURN_IF_ERROR(worker->root());
    std::string directory;
    RETURN_IF_ERROR(storage::current_kernel_directory(directory));
    return directory == std::string(context.env_dir) + "/" ? KModErr::OK : KModErr::ERR_MODULE_ROOT_KEY;
}

KModErr initialize_core(helper_context& context, std::optional<storage::WorkerScope>& worker) {
    using namespace default_modules;
    bind();
    const bool helper = kernel_module::maplesu_request_auth_helper(
        kernel_module::maplesu_request_auth_state());
    RETURN_IF_ERROR(stage(context, "config-root rc=", module_root::set_current_root(false)));
    std::string mode_text;
    RETURN_IF_ERROR(stage(context, "install.mode rc=", read_config(context, "install.mode", mode_text)));
    RETURN_IF_ERROR(stage(context, "allocation-reset rc=", reset_boot_allocation_state(context)));
    if (helper) {
        std::string native_directory;
        RETURN_IF_ERROR(stage(context, "native-su-storage rc=", storage::current_system_directory(native_directory)));
        RETURN_IF_ERROR(stage(context, "native-su-executable rc=", maplesu_prepare_su_exec_directory(native_directory.c_str())));
    }
    install::state::VendorAttempt vendor;
    const auto observation = [&](const char* name, install::state::Result value) {
        install::state::ErrnoGuard restore;
        if (!value.code) return;
        helper_log_error(&context, name, value.code);
        helper_log_error(&context, "vendor-state phase=", static_cast<uint32_t>(value.phase));
        helper_log_error(&context, "vendor-state applied=", value.applied ? 1 : 0);
    };
    auto begin = vendor.begin(context.boot_id);
    if (begin.code != ENODATA) observation("vendor-state-begin error=", begin);
    if (helper) {
        if (vendor.begin_pending()) {
            timespec now{};
            if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) begin = {errno, install::state::Phase::Gateway, true};
            else {
                const int64_t limit = int64_t(now.tv_sec) * 1000000000 + now.tv_nsec + 30000000000LL;
                const int64_t previous = maplesu_request_operation_deadline_nanos();
                const int64_t deadline = previous && previous < limit ? previous : limit;
                struct RestoreDeadline {
                    int64_t previous;
                    ~RestoreDeadline() { maplesu_request_set_operation_deadline_nanos(previous); }
                } restore{maplesu_request_set_operation_deadline_nanos(deadline)};
                begin = vendor.resume_begin();
            }
            observation("vendor-state-resume error=", begin);
        }
        if (begin.code) {
            // Unknown or final BEGIN failures retain their original receipt.
            // A completed BEGIN is only coordinated by reads, never replayed.
            if (begin.code > 0 && begin.code <= 4095) errno = static_cast<int>(begin.code);
            return begin.code < -4095 ? static_cast<KModErr>(begin.code) : KModErr::ERR_MODULE_TEST_CHANNEL;
        }
        std::string native_directory;
        RETURN_IF_ERROR(stage(context, "native-su-storage rc=", storage::current_system_directory(native_directory)));
        const std::string native_su = native_directory + "su";
        RETURN_IF_ERROR(stage(context, "native-su-factory rc=", module_su_redirect::init(native_su.c_str(), false)));
    }
    const auto vendor_stage = [&](unsigned index, const char* name, auto init) {
        observation("vendor-state-before error=", vendor.before(index));
        const KModErr result = stage(context, name, init());
        observation("vendor-state-complete error=", vendor.complete(index, static_cast<int64_t>(result)));
        return result;
    };
    KModErr oem = vendor_stage(0, "oem-mtk rc=", [] { return module_bypass_mtk_mkp::init(); });
    if (is_ok(oem)) oem = vendor_stage(1, "oem-oplus-guard rc=", [] { return module_bypass_oplus_secure_guard::init(); });
    if (is_ok(oem)) (void)vendor_stage(2, "oem-oplus-inte rc=", [] { return module_bypass_oplus_inte::init(); });
    RETURN_IF_ERROR(stage(context, "root rc=", module_root::set_current_root(false)));
    storage::StorageContext storage_context;
    RETURN_IF_ERROR(stage(context, "root-storage rc=", storage::current_context(storage_context)));
    RETURN_IF_ERROR(stage(context, "root-environment rc=",
        module_root::init_anti_detect_root_env({storage_context.locator.kernel_component,
                                             storage_context.locator.system_component}, false)));
    std::string system_directory;
    RETURN_IF_ERROR(stage(context, "su-storage rc=", storage::current_system_directory(system_directory)));
    const std::string su = system_directory + "su";
    RETURN_IF_ERROR(stage(context, "su-redirect rc=", module_su_redirect::init(su.c_str(), false)));
    if (helper) {
        RETURN_IF_ERROR(stage(context, "proc-worker rc=", select_worker(context, worker,
            kernel_module::RequestAuthMode::ManagerOwner)));
        RETURN_IF_ERROR(module_su_redirect::add_su_allowlist(nullptr));
    }
    (void)stage(context, "proc-bootconfig rc=", module_proc_bootconfig::init());
    (void)stage(context, "proc-cmdline rc=", module_proc_cmdline::init());
    if (helper) RETURN_IF_ERROR(stage(context, "selinux-worker rc=", select_worker(context, worker,
        kernel_module::RequestAuthMode::EarlyHelper)));
    // Re-read configuration at the same boundary as the original native chain.
    RETURN_IF_ERROR(stage(context, "selinux-config-root rc=", module_root::set_current_root(false)));
    RETURN_IF_ERROR(stage(context, "selinux-install.mode rc=", read_config(context, "install.mode", mode_text)));
    const auto mode = mode_text == "hotload" ? maplesu::sdk::InstallMode::HotLoad : maplesu::sdk::InstallMode::Boot;
    std::string exploit_text;
    RETURN_IF_ERROR(stage(context, "install_config.exploit rc=",
                          read_config(context, "install_config.exploit", exploit_text)));
    // Preserve the existing parser: magica currently selects None in the boot helper.
    const auto exploit = exploit_text == "cve2026_43499" ? maplesu::sdk::ExploitMethod::CVE2026_43499 :
                                                       maplesu::sdk::ExploitMethod::None;
    // The policy DSO has its own SDK instance and real-Root session. Retire
    // this restricted helper session before crossing that instance boundary.
    if (helper && worker) {
        const auto closed = worker->close_checked();
        worker.reset();
        if (is_failed(closed)) return closed;
    }
    char message[96];
    const int policy = helper_policy_start(&context, message, sizeof(message));
    context.policy_error = policy;
    helper_log_error(&context, "policy rc=", policy);
    if (policy) helper_log_pair(&context, "policy detail: ", message);
    // Legacy SELinux status/property/ADB compatibility is not part of the native SU factory.
    // Keep its explicit non-helper path and actual failure result.
    if (!helper) RETURN_IF_ERROR(stage(context, "selinux-native rc=", module_selinux::init(mode, exploit)));
    if (helper) RETURN_IF_ERROR(stage(context, "tombstone-worker rc=", select_worker(context, worker,
        kernel_module::RequestAuthMode::ManagerOwner)));
    (void)stage(context, "tombstone rc=", module_tombstone_purge::init(false, false));
    if (helper) RETURN_IF_ERROR(stage(context, "identity-worker rc=", select_worker(context, worker,
        kernel_module::RequestAuthMode::EarlyHelper)));
    helper_log_error(&context, "identity-launch rc=", maplesu_environment_identity_start());
    return KModErr::OK;
}

KModErr initialize_modules(helper_context& context) {
    context.capability_stage = 'U';
    context.capability_error = HELPER_E_UNKNOWN;
    if (context.policy_ready) {
        std::vector<module_runtime::Record> results;
        const auto batch = module_runtime::run_boot_batch(sdk_version(), results);
        stage(context, "module-batch rc=", batch.first_error);
        if (is_failed(batch.bootstrap_error))
            return stage(context, "module-batch-bootstrap rc=", batch.bootstrap_error);
        if (is_failed(batch.first_error)) {
            context.capability_error = static_cast<helper_i64>(batch.first_error);
            return KModErr::OK;
        }
        context.capability_stage = 'C';
        context.capability_error = 0;
    } else {
        helper_log(&context, "module-batch gated: policy is not ready");
        context.capability_stage = context.policy_error ? 'P' : 'U';
        context.capability_error = context.policy_error ? context.policy_error : HELPER_E_UNKNOWN;
    }
    return KModErr::OK;
}

KModErr initialize(helper_context& context, std::optional<storage::WorkerScope>& worker) {
    RETURN_IF_ERROR(initialize_core(context, worker));
    return initialize_modules(context);
}

int load_single(helper_context& context, const char* id) {
    storage::WorkerScope worker(id);
    const KModErr rooted = worker.root();
    if (is_failed(rooted)) { stage(context, "single-root rc=", rooted); return HELPER_EXIT_ENVIRONMENT; }
    const auto result = module_runtime::run_single(id, sdk_version());
    helper_log_error(&context, "single-loader rc=", static_cast<int64_t>(result.loader));
    helper_log_error(&context, "single-main rc=", result.entry);
    if (result.skipped) helper_log(&context, "single-module skipped");
    const bool succeeded = (is_ok(result.loader) && result.entry == 0) || result.skipped;
    const KModErr closed = worker.close_checked();
    if (is_failed(closed)) helper_log_error(&context, "single-worker-close rc=", static_cast<int64_t>(closed));
    return succeeded && is_ok(closed) ? HELPER_EXIT_OK : HELPER_EXIT_ENVIRONMENT;
}
}
