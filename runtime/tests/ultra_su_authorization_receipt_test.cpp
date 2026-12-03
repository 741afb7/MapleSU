// Real authorization JSON writer and cJSON; allocation failures are fixture seams.
#include "su_authorization_receipt.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace fixture {
unsigned checks, failures, optional_allocations, fail_allocation, cpp_allocations, fail_cpp_allocation;
cJSON* active_root;
bool injecting;
cJSON* field(const cJSON* object, const char* name) {
    return cJSON_GetObjectItemCaseSensitive(object, name);
}
bool optional_started() {
    return injecting && field(field(active_root, "data"), "authorizationResult") &&
        field(field(field(active_root, "data"), "authorizationResult"), "diagnosticsComplete");
}
void* allocate(size_t bytes) {
    if (optional_started() && ++optional_allocations == fail_allocation) { errno = ENOMEM; return nullptr; }
    return std::malloc(bytes);
}
void check(bool value, const char* text, int line) {
    ++checks;
    if (!value) { ++failures; std::fprintf(stderr, "%d: %s\n", line, text); }
}
#define CHECK(value) fixture::check((value), #value, __LINE__)
bool number(const cJSON* object, const char* name, double value) {
    const auto* item = field(object, name);
    return cJSON_IsNumber(item) && item->valuedouble == value;
}
bool text(const cJSON* object, const char* name, const char* value) {
    const auto* item = field(object, name);
    return cJSON_IsString(item) && std::strcmp(item->valuestring, value) == 0;
}
maplesu::su_auth::ResultV1 business_result() {
    using namespace maplesu::su_auth;
    ResultV1 result(Operation::Add);
    result.resultCode = result.primaryErrorCode = -19997;
    result.primaryPhase = 42;
    result.commitState = static_cast<uint32_t>(Commit::Unknown);
    result.restoreState = static_cast<uint32_t>(Restore::NotNeeded);
    result.deliveryState = static_cast<uint32_t>(Delivery::Unknown);
    result.transportStatus = static_cast<uint32_t>(Transport::Complete);
    result.childWaitStatusValid = 1;
    result.recoveryCount = result.recoveryTotal = 1;
    result.recovery[0].phase = 100;
    result.recovery[0].errorCode = -19933;
    return result;
}
void set_native(bool available) {
    using namespace maplesu::su_auth;
    auto& value = uid_write_diagnostic_state();
    value = {};
    if (!available) return;
    value.available = 1;
    value.actionStage = 2;
    value.actionCode = INT64_MIN;
    value.actionErrno = ESTALE;
    value.authMode = 1;
    value.syncAttemptCount = UINT32_MAX;
    value.syncCode = INT64_MAX;
    value.syncErrno = EPERM;
    value.managementStatus = -ESTALE;
    value.managementEffects = UINT32_MAX;
    value.managementResult = UINT64_MAX;
    value.managementCommand = 22;
    value.managementCompleted = 1;
    value.managementHasHandle = 1;
    value.closeCode = INT64_MIN;
    value.closeErrno = EIO;
    value.closeCompleted = 1;
}
cJSON* run(unsigned fail_json = 0, unsigned fail_cpp = 0) {
    active_root = cJSON_CreateObject();
    optional_allocations = cpp_allocations = 0;
    fail_allocation = fail_json;
    fail_cpp_allocation = fail_cpp;
    injecting = true;
    errno = EBUSY;
    cJSON* answer = maplesu::ultra::write_authorization_result(active_root, business_result());
    const int result_errno = errno;
    injecting = false;
    CHECK(result_errno == EBUSY);
    CHECK(answer == field(active_root, "data"));
    CHECK(answer != nullptr);
    return active_root;
}
void check_core(const cJSON* root) {
    const auto* detail = field(field(root, "data"), "authorizationResult");
    CHECK(cJSON_IsObject(detail));
    CHECK(number(detail, "schemaVersion", 1));
    CHECK(cJSON_IsTrue(field(detail, "operationResultAvailable")));
    CHECK(number(detail, "operation", 1) && text(detail, "resultCode", "-19997"));
    CHECK(number(detail, "commitState", 0) && number(detail, "restoreState", 1) && number(detail, "deliveryState", 0));
    CHECK(text(detail, "primaryErrorCode", "-19997") && number(detail, "primaryPhase", 42));
    CHECK(number(detail, "recoveryCount", 1) && number(detail, "recoveryTotal", 1));
    const auto* recovery = field(detail, "recovery");
    CHECK(cJSON_IsArray(recovery) && cJSON_GetArraySize(recovery) == 1);
    CHECK(number(cJSON_GetArrayItem(recovery, 0), "phase", 100) && text(cJSON_GetArrayItem(recovery, 0), "errorCode", "-19933"));
    const auto* transport = field(detail, "transport");
    CHECK(cJSON_IsObject(transport) && number(transport, "status", 1) && number(transport, "errno", 0));
    CHECK(number(transport, "childWaitStatus", 0) && cJSON_IsTrue(field(transport, "valid")));
    CHECK(cJSON_IsTrue(field(detail, "diagnosticsComplete")));
}
const cJSON* native(const cJSON* root) {
    return field(field(field(root, "data"), "authorizationResult"), "nativeDiagnostic");
}
}

void* operator new(size_t bytes) {
    if (fixture::optional_started() && ++fixture::cpp_allocations == fixture::fail_cpp_allocation) {
        errno = ENOMEM;
        throw std::bad_alloc();
    }
    if (void* memory = std::malloc(bytes ? bytes : 1)) return memory;
    throw std::bad_alloc();
}
void operator delete(void* memory) noexcept { std::free(memory); }
void operator delete(void* memory, size_t) noexcept { std::free(memory); }

int main() {
    using namespace fixture;
    cJSON_Hooks hooks{allocate, std::free};
    cJSON_InitHooks(&hooks);
    CHECK(!maplesu::ultra::write_authorization_result(nullptr, business_result()));
    set_native(false);
    cJSON* root = run();
    check_core(root);
    CHECK(cJSON_IsObject(native(root)) && number(native(root), "schemaVersion", 1));
    CHECK(cJSON_IsFalse(field(native(root), "available")) && cJSON_GetArraySize(native(root)) == 2);
    const unsigned absent_allocations = optional_allocations;
    CHECK(absent_allocations > 0);
    cJSON_Delete(root);
    for (unsigned fail = 1; fail <= absent_allocations; ++fail) {
        root = run(fail);
        check_core(root);
        CHECK(!native(root));
        cJSON_Delete(root);
    }

    set_native(true);
    root = run();
    check_core(root);
    const auto* diagnostic = native(root);
    CHECK(cJSON_IsObject(diagnostic) && cJSON_GetArraySize(diagnostic) == 18);
    CHECK(cJSON_IsTrue(field(diagnostic, "available")) && number(diagnostic, "actionStage", 2));
    CHECK(text(diagnostic, "actionCode", "-9223372036854775808"));
    CHECK(text(diagnostic, "syncCode", "9223372036854775807"));
    CHECK(text(diagnostic, "managementResult", "18446744073709551615"));
    CHECK(text(diagnostic, "closeCode", "-9223372036854775808"));
    CHECK(number(diagnostic, "actionErrno", ESTALE) && number(diagnostic, "syncErrno", EPERM));
    CHECK(number(diagnostic, "authMode", 1) && number(diagnostic, "syncAttemptCount", UINT32_MAX));
    CHECK(number(diagnostic, "managementStatus", -ESTALE) && number(diagnostic, "managementEffects", UINT32_MAX));
    CHECK(number(diagnostic, "managementCommand", 22) && cJSON_IsTrue(field(diagnostic, "managementCompleted")));
    CHECK(cJSON_IsTrue(field(diagnostic, "managementHasHandle")) && cJSON_IsTrue(field(diagnostic, "closeCompleted")));
    CHECK(number(diagnostic, "closeErrno", EIO));
    const unsigned present_allocations = optional_allocations, present_cpp_allocations = cpp_allocations;
    CHECK(present_allocations > absent_allocations && present_cpp_allocations == 4);

    cJSON* data = field(root, "data");
    cJSON* same_detail = field(data, "authorizationResult");
    cJSON_AddStringToObject(data, "otherOperation", "discarded");
    cJSON_AddStringToObject(data, "stage", "discarded");
    maplesu::ultra::retain_authorization_result_on_process_failure(root);
    CHECK(field(root, "data") == data && field(data, "authorizationResult") == same_detail);
    CHECK(cJSON_GetArraySize(data) == 1 && native(root) == diagnostic);
    check_core(root);
    CHECK(text(native(root), "managementResult", "18446744073709551615"));
    cJSON_Delete(root);

    for (unsigned fail = 1; fail <= present_allocations; ++fail) {
        root = run(fail);
        check_core(root);
        CHECK(!native(root));
        cJSON_Delete(root);
    }
    for (unsigned fail = 1; fail <= present_cpp_allocations; ++fail) {
        root = run(0, fail);
        check_core(root);
        CHECK(cpp_allocations == fail && !native(root));
        cJSON_Delete(root);
    }

    root = run();
    set_native(false);
    data = maplesu::ultra::write_authorization_result(root, business_result());
    CHECK(data == field(root, "data") && cJSON_IsFalse(field(native(root), "available")));
    CHECK(!field(native(root), "actionCode") && cJSON_GetArraySize(data) == 1);
    check_core(root);
    cJSON_Delete(root);

    root = cJSON_CreateObject();
    data = cJSON_AddObjectToObject(root, "data");
    cJSON_AddStringToObject(data, "otherOperation", "discarded");
    maplesu::ultra::retain_authorization_result_on_process_failure(root);
    CHECK(!field(root, "data"));
    cJSON_Delete(root);
    active_root = nullptr;
    cJSON_InitHooks(nullptr);
    std::printf("SU authorization JSON checks=%u failures=%u optionalAllocations=%u cppAllocations=%u\n",
        checks, failures, present_allocations, present_cpp_allocations);
    return failures ? 1 : 0;
}
