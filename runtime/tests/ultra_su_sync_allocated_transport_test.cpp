// Production packet encoding and complete wire/typed validators; syscall and
// current identity are explicit host fixtures, not a native/device receipt.
#include "maplesu_request_private.h"
#include "kernel_read_metadata.h"
#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <new>
#include <string>
#include <vector>

#undef EINPROGRESS
#define EINPROGRESS 115
#ifndef EPROTO
#define EPROTO 71
#endif
#ifndef ESTALE
#define ESTALE 116
#endif

namespace {
std::string scenario;
unsigned dispatches = 0;
bool identity_live = true;
constexpr maplesu_host_instance host{0x1122334455667788, 0x8877665544332211};
constexpr uint64_t revision = 17, controller = 0x99, candidate = 0x41;
int32_t wire_status = 0;
uint32_t wire_effects = 0;
uint64_t wire_result = revision, wire_handle = 0;
#define CHECK(value) do { if (!(value)) { std::fprintf(stderr, "FAIL %s:%d %s errno=%d dispatches=%u\n", scenario.c_str(), __LINE__, #value, errno, dispatches); std::exit(1); } } while (0)
unsigned fixture_getuid() { return 0; }
int fixture_getpid() { return 73; }
long fixture_syscall(long number, ...) {
    va_list args;
    va_start(args, number);
    const auto* packet = va_arg(args, const uint8_t*);
    va_end(args);
    constexpr size_t prefix = sizeof(MAPLESU_OWNER_ENVELOPE_PREFIX) - 1;
    CHECK(number == 221 && prefix == 48);
    CHECK(!std::memcmp(packet, MAPLESU_OWNER_ENVELOPE_PREFIX, prefix));
    std::array<uint8_t, 18> frame{};
    for (size_t i = 0; i < frame.size(); ++i) {
        CHECK(packet[prefix + i] && packet[prefix + 18 + i]);
        frame[i] = packet[prefix + i] + packet[prefix + 18 + i];
    }
    uint64_t pointer = 0, reserved = 1;
    std::memcpy(&reserved, frame.data() + 2, sizeof(reserved));
    std::memcpy(&pointer, frame.data() + 10, sizeof(pointer));
    CHECK(frame[0] == 52 && frame[1] == MAPLESU_REQUEST_SELECTOR_SUB && !reserved);
    CHECK(!packet[prefix + 36]);
    const auto& request = *reinterpret_cast<const maplesu_request_owner_v3*>(pointer);
    CHECK(request.magic == MAPLESU_REQUEST_MAGIC && request.version == MAPLESU_OWNER_PROTOCOL_VERSION);
    CHECK(request.length == sizeof(request) && request.command == MAPLESU_REQUEST_UID_COMMIT);
    CHECK(request.expected_epoch == 7 && request.request_id && request.response_user);
    const auto& operation = *reinterpret_cast<const maplesu_management_v3*>(request.arg1);
    CHECK(operation.host.low == host.low && operation.host.high == host.high && operation.session == 0x91);
    CHECK(!operation.data_user && !operation.length && !operation.flags);
    CHECK(operation.handle == (scenario.rfind("nonzero-", 0) == 0 ? candidate : 0));
    CHECK(operation.address == (operation.handle ? controller : 110499));
    ++dispatches;
    if (scenario == "unknown") return -1;
    maplesu_response_owner_v3 response{};
    response.completion_magic = MAPLESU_RESPONSE_MAGIC;
    response.version = MAPLESU_OWNER_PROTOCOL_VERSION;
    response.length = sizeof(response);
    response.command = request.command;
    response.request_id = request.request_id;
    response.status = wire_status;
    response.metadata_length = wire_effects;
    response.metadata_address = wire_handle;
    response.result = wire_result;
    if (scenario == "wrong-request") ++response.request_id;
    std::memcpy(reinterpret_cast<void*>(request.response_user), &response, sizeof(response));
    if (scenario == "identity-after-completion") identity_live = false;
    return -1; // Real dispatch consumes the completion, not the execve return.
}
}

namespace maplesu::deadline { inline bool available() { return true; } }
namespace kernel_module {
enum class KernelCmdFlag : uint8_t { SET_SUID_SGID = 52 };
constexpr size_t kFrameSize = 18, kMaskSize = 18, kPacketTrailer = 1;
constexpr size_t kRootKeyMaxLen = 1024, kRootKeyMinLen = 16;
constexpr long kKernelRequestSyscall = 221;
std::atomic<uint64_t> request_sequence{0};
struct { RequestOwnerBinding binding{}; } owner_channel;
struct { RequestOwnerBinding binding{}; bool uncertain = false; } owner_management;
RequestManagementReply management_reply;
uint64_t maplesu_request_auth_state() { return 5; }
const char* current_module_root_key() { CHECK(false); return nullptr; }
bool owner_identity_matches(const RequestOwnerBinding& binding) {
    return identity_live && binding.auth_state == 5 && binding.process == 73 &&
        binding.epoch == 7 && !binding.full_uid && !binding.actual_uid &&
        binding.host.low == host.low && binding.host.high == host.high;
}
KModErr exchange_v2(uint32_t, uint64_t, uint64_t, bool,
    maplesu_response_owner_v3&, bool&, bool) { CHECK(false); return KModErr::ERR_MODULE_TEST_CHANNEL; }
#define syscall fixture_syscall
#define getuid fixture_getuid
#define getpid fixture_getpid
#include "transport-production.inc"
#undef getpid
#undef getuid
#undef syscall
}

int main(int argc, char** argv) {
    CHECK(argc == 2);
    scenario = argv[1];
    wire_effects = MAPLESU_EFFECT_ALLOCATED;
    bool valid = true;
    if (scenario == "allocated-pending") {
        wire_status = -EINPROGRESS; wire_effects |= MAPLESU_EFFECT_PENDING; wire_result = 0;
    } else if (scenario == "allocated-committed" || scenario == "identity-after-completion") {
        wire_effects |= MAPLESU_EFFECT_COMMITTED | MAPLESU_EFFECT_REFERENCE_DROPPED;
    } else if (scenario == "allocated-committed-pending") {
        wire_status = -EINPROGRESS;
        wire_effects |= MAPLESU_EFFECT_COMMITTED | MAPLESU_EFFECT_REFERENCE_DROPPED | MAPLESU_EFFECT_PENDING;
    } else if (scenario == "unchanged-success") {
        wire_effects = 0;
    } else if (scenario == "nonzero-valid-commit") {
        wire_effects = MAPLESU_EFFECT_COMMITTED | MAPLESU_EFFECT_REFERENCE_DROPPED;
        wire_handle = controller;
    } else if (scenario == "nonzero-allocated-commit") {
        wire_effects |= MAPLESU_EFFECT_COMMITTED | MAPLESU_EFFECT_REFERENCE_DROPPED;
        wire_handle = controller; valid = false;
    } else if (scenario == "nonzero-allocated-pending") {
        wire_status = -EINPROGRESS; wire_effects |= MAPLESU_EFFECT_PENDING;
        wire_result = 0; wire_handle = controller; valid = false;
    } else if (scenario == "private-handle") {
        wire_status = -EINPROGRESS; wire_effects |= MAPLESU_EFFECT_PENDING;
        wire_result = 0; wire_handle = candidate; valid = false;
    } else if (scenario == "unconsumed-commit") {
        wire_effects |= MAPLESU_EFFECT_COMMITTED; valid = false;
    } else if (scenario == "unknown-effect") {
        wire_status = -EINPROGRESS; wire_effects |= MAPLESU_EFFECT_PENDING | MAPLESU_EFFECT_WRITTEN;
        wire_result = 0; valid = false;
    } else if (scenario == "unknown" || scenario == "wrong-request") {
        wire_status = -EINPROGRESS; wire_effects |= MAPLESU_EFFECT_PENDING; wire_result = 0; valid = false;
    } else CHECK(false);
    kernel_module::RequestOwnerBinding binding{};
    binding.auth_state = 5; binding.process = 73; binding.epoch = 7; binding.host = host;
    kernel_module::owner_channel.binding = kernel_module::owner_management.binding = binding;
    maplesu_management_v3 operation{};
    operation.host = host; operation.session = 0x91;
    operation.handle = scenario.rfind("nonzero-", 0) == 0 ? candidate : 0;
    operation.address = operation.handle ? controller : 110499;
    const auto error = kernel_module::management_exchange(MAPLESU_REQUEST_UID_COMMIT, operation, binding);
    const auto& reply = kernel_module::management_reply;
    CHECK(dispatches == 1);
    if (valid) {
        CHECK(reply.completed && reply.command == MAPLESU_REQUEST_UID_COMMIT);
        CHECK(reply.status == wire_status && reply.effects == wire_effects);
        CHECK(reply.result == wire_result && reply.handle == wire_handle);
        if (scenario == "identity-after-completion") {
            CHECK(error == KModErr::ERR_MODULE_ROOT_KEY && kernel_module::owner_management.uncertain);
        } else {
            CHECK(!kernel_module::owner_management.uncertain);
            CHECK(wire_status ? error == KModErr::ERR_MODULE_TEST_CHANNEL : error == KModErr::OK);
        }
    } else {
        CHECK(error != KModErr::OK && !reply.completed && kernel_module::owner_management.uncertain);
    }
    std::printf("PASS %s completed=%u status=%d effects=%u result=%llu dispatches=%u\n",
        scenario.c_str(), reply.completed, reply.status, reply.effects,
        static_cast<unsigned long long>(reply.result), dispatches);
}
