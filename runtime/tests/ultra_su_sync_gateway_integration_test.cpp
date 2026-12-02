// Exact SDK sync/session/packet/readback bodies share one host syscall seam.
// Metadata discovery, current identity, clock/poll and non-exercised protocols
// are explicit boundaries. This fixture does not emulate a native kernel.
#include "maplesu_request_private.h"
#include "kernel_read_metadata.h"
#include "su_uid_profile_private.h"
#include "su_uid_copies.h"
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
#include <time.h>
#include <vector>

// Match the Linux errno values carried by the real owner protocol.
#undef EINPROGRESS
#define EINPROGRESS 115
#undef ETIMEDOUT
#define ETIMEDOUT 110
#ifndef EPROTO
#define EPROTO 71
#endif
#ifndef ESTALE
#define ESTALE 116
#endif
#ifndef EOPNOTSUPP
#define EOPNOTSUPP 95
#endif

namespace {
std::string scenario;
unsigned opens = 0, closes = 0, commits = 0, reads = 0, waits = 0, checks = 0;
uint64_t auth_state = 5, last_request = 0;
int64_t now = 10, budget = 10000010;
constexpr maplesu_host_instance host{0x1122334455667788, 0x8877665544332211};
constexpr uint64_t revision = 17, session = 0x91;
constexpr uint32_t target_uid = 110499;
std::vector<uint32_t> commands;
std::vector<int32_t> commit_statuses;
std::vector<uint32_t> commit_effects;
#define CHECK(value) do { ++checks; if (!(value)) { std::fprintf(stderr, "FAIL %s:%d %s errno=%d opens=%u commits=%u reads=%u waits=%u\n", scenario.c_str(), __LINE__, #value, errno, opens, commits, reads, waits); std::exit(1); } } while (0)
unsigned fixture_getuid() { return 0; }
int fixture_getpid() { return 73; }
int fixture_clock(int, timespec* value) {
    value->tv_sec = now / 1000000000;
    value->tv_nsec = now % 1000000000;
    return 0;
}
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
    CHECK(request.length == sizeof(request) && request.expected_epoch == 7);
    CHECK(request.request_id > last_request && request.response_user);
    last_request = request.request_id;
    commands.push_back(request.command);
    const auto& operation = *reinterpret_cast<const maplesu_management_v3*>(request.arg1);
    CHECK(!request.arg0 && operation.host.low == host.low && operation.host.high == host.high);
    CHECK(!operation.handle && !operation.flags);
    maplesu_response_owner_v3 response{};
    response.completion_magic = MAPLESU_RESPONSE_MAGIC;
    response.version = MAPLESU_OWNER_PROTOCOL_VERSION;
    response.length = sizeof(response);
    response.command = request.command;
    response.request_id = request.request_id;
    if (request.command == MAPLESU_REQUEST_SESSION_OPEN) {
        CHECK(!operation.session && !operation.address && !operation.data_user && !operation.length);
        CHECK(++opens <= (scenario == "session-reopened-wait" ? 2U : 1U));
        response.result = session + opens - 1;
    } else if (request.command == MAPLESU_REQUEST_SESSION_CLOSE) {
        CHECK(scenario == "session-reopened-wait" && !operation.session);
        CHECK(!operation.address && !operation.data_user && !operation.length);
        CHECK(++closes == 1);
        response.metadata_length = MAPLESU_EFFECT_SESSION_CLOSED;
    } else if (request.command == MAPLESU_REQUEST_UID_COMMIT) {
        CHECK(operation.session == session + opens - 1 && operation.address == target_uid);
        CHECK(!operation.data_user && !operation.length);
        ++commits;
        const unsigned pending = scenario == "repeated-pending" || scenario == "session-reopened-wait" ? 3 : 1;
        if (scenario == "unknown" || (scenario == "pending-then-unknown" && commits == 2)) return -1;
        if (commits <= pending) {
            response.status = -EINPROGRESS;
            response.metadata_length = MAPLESU_EFFECT_ALLOCATED | MAPLESU_EFFECT_PENDING;
            if (scenario == "committed-pending") {
                response.metadata_length |= MAPLESU_EFFECT_COMMITTED | MAPLESU_EFFECT_REFERENCE_DROPPED;
                response.result = revision - 1;
            }
        } else {
            response.metadata_length = MAPLESU_EFFECT_COMMITTED | MAPLESU_EFFECT_REFERENCE_DROPPED;
            response.result = revision;
        }
        commit_statuses.push_back(response.status);
        commit_effects.push_back(response.metadata_length);
        if (scenario == "identity-after-completion") auth_state += 4;
    } else if (request.command == MAPLESU_REQUEST_UID_READBACK) {
        CHECK(operation.session == session + opens - 1 && !operation.address);
        CHECK(operation.data_user && operation.length == sizeof(maplesu_uid_readback_v3));
        ++reads;
        const auto& read = *reinterpret_cast<const maplesu_uid_readback_v3*>(operation.data_user);
        CHECK(read.destination_user && read.capacity == MAPLESU_UID_SNAPSHOT_MAX_RECORDS);
        CHECK(read.expected_revision == revision);
        if (scenario == "readback-error") {
            response.status = -EACCES;
        } else {
            maplesu_uid_metadata_v3 metadata{};
            metadata.schema = MAPLESU_UID_SNAPSHOT_SCHEMA;
            metadata.record_bytes = sizeof(maplesu_uid_record_v3);
            metadata.content_revision = scenario == "readback-revision-mismatch" ? revision + 1 : revision;
            metadata.host = host;
            metadata.count = 1;
            maplesu_uid_record_v3 row{};
            row.full_uid = target_uid;
            row.decision = 1;
            row.installation_generation = 7;
            row.profile_revision = 11;
            std::strcpy(row.package, "dev.fixture.app");
            auto* destination = reinterpret_cast<uint8_t*>(read.destination_user);
            std::memcpy(destination, &metadata, sizeof(metadata));
            std::memcpy(destination + sizeof(metadata), &row, sizeof(row));
            response.result = revision;
        }
    } else CHECK(false);
    std::memcpy(reinterpret_cast<void*>(request.response_user), &response, sizeof(response));
    return -1; // Completion is carried by the owner response, not syscall return.
}
}

extern "C" int64_t maplesu_request_operation_deadline_nanos() noexcept { return budget; }
#define clock_gettime fixture_clock
#include "deadline-production.inc"
#undef clock_gettime
namespace kernel_module { void fixture_replace_session(); }
static int ppoll(void*, unsigned count, const timespec* timeout, const void*) {
    CHECK(!count && timeout);
    ++waits;
    const int64_t duration = int64_t(timeout->tv_sec) * 1000000000 + timeout->tv_nsec;
    CHECK(duration > 0 && duration <= 1000000);
    now += duration;
    if (scenario == "binding-change-wait") auth_state += 4;
    if (scenario == "session-reopened-wait" && waits == 2) kernel_module::fixture_replace_session();
    return 0;
}

namespace kernel_module {
enum class KernelCmdFlag : uint8_t { SET_SUID_SGID = 52 };
constexpr size_t kFrameSize = 18, kMaskSize = 18, kPacketTrailer = 1;
constexpr size_t kRootKeyMaxLen = 1024, kRootKeyMinLen = 16;
constexpr long kKernelRequestSyscall = 221;
std::atomic<uint64_t> request_sequence{0};
struct OwnerChannel {
    bool ready = true;
    uint64_t descriptor = 0x88;
    maplesu_metadata_owner_v3 metadata{};
    RequestOwnerBinding binding{};
} owner_channel;
struct OwnerAllocation { uint64_t address, handle; uint32_t length; };
struct OwnerPublication { uint64_t id = 0; uint32_t count = 0; std::array<uint64_t, 64> handles{}; };
struct {
    uint64_t session = 0;
    RequestOwnerBinding binding{};
    bool uncertain = false;
    std::vector<OwnerAllocation> allocations;
    std::vector<OwnerPublication> publications;
} owner_management;
RequestManagementReply management_reply;
RequestUidReadbackDiagnostic uid_readback_diagnostic;
struct { bool matches() const { CHECK(false); return false; } } key_management_identity;
uint64_t maplesu_request_auth_state() { return auth_state; }
void management_reset_after_fork() { CHECK(fixture_getpid() == 73); }
const char* current_module_root_key() { CHECK(false); return nullptr; }
KModErr exchange_v2(uint32_t, uint64_t, uint64_t, bool,
    maplesu_response_owner_v3&, bool&, bool) { CHECK(false); return KModErr::ERR_MODULE_TEST_CHANNEL; }
KModErr key_management_session(bool&) { CHECK(false); return KModErr::ERR_MODULE_TEST_CHANNEL; }
KModErr helper_management_channel(maplesu_metadata_owner_v3&, uint64_t&, RequestOwnerBinding&) {
    CHECK(false); return KModErr::ERR_MODULE_TEST_CHANNEL;
}
KModErr maplesu_request_credential_channel(bool&, uint64_t&) {
    CHECK(false); return KModErr::ERR_MODULE_TEST_CHANNEL;
}
KModErr maplesu_request_owner_channel(maplesu_metadata_owner_v3& metadata,
    uint64_t& descriptor, RequestOwnerBinding& binding) {
    // Discovery is deliberately held stable. Session's real binding validator
    // must prevent a later mutation when the current auth state changes.
    metadata = owner_channel.metadata;
    descriptor = owner_channel.descriptor;
    binding = owner_channel.binding;
    return KModErr::OK;
}
// Post-readback binding loss is outside these scenarios; fail loudly if hit.
KModErr owner_failed(KModErr, uint64_t) { CHECK(false); return KModErr::ERR_MODULE_TEST_CHANNEL; }
#define syscall fixture_syscall
#define getuid fixture_getuid
#define getpid fixture_getpid
#include "gateway-production.inc"
#undef getpid
#undef getuid
#undef syscall
void fixture_replace_session() {
    const auto discovery = owner_channel;
    CleanupReceiptScope keep_outer_receipt;
    CHECK(maplesu_request_owner_close() == KModErr::OK);
    CHECK(!owner_management.session);
    owner_channel = discovery; // Same metadata discovery boundary, same binding.
    CHECK(management_session() == KModErr::OK);
    CHECK(owner_management.session == session + 1);
}
}
#include "owner-runtime-production.inc"

int main(int argc, char** argv) {
    CHECK(argc == 2);
    scenario = argv[1];
    auto& binding = kernel_module::owner_channel.binding;
    binding.auth_state = auth_state;
    binding.process = 73;
    binding.epoch = 7;
    binding.host = host;
    kernel_module::owner_channel.metadata.common.capabilities =
        MAPLESU_MANAGEMENT_CAPABILITIES | MAPLESU_CAP_UID_SNAPSHOT;
    const auto original_budget = budget;
    maplesu::su_auth::ResultV1 result(maplesu::su_auth::Operation::Add);
    const auto error = maplesu::su_auth::detail::owner_runtime_sync(
        target_uid, "dev.fixture.app", true, result);
    const auto reply = kernel_module::maplesu_request_management_reply();
    CHECK(budget == original_budget && opens == (scenario == "session-reopened-wait" ? 2U : 1U));
    CHECK(closes == (scenario == "session-reopened-wait" ? 1U : 0U));
    CHECK(result.commitState == static_cast<uint32_t>(maplesu::su_auth::Commit::Unknown));
    const bool success = scenario == "pending" || scenario == "committed-pending" || scenario == "repeated-pending";
    if (success) {
        const unsigned count = scenario == "repeated-pending" ? 4 : 2;
        CHECK(error == KModErr::OK && commits == count && waits == count - 1 && reads == 1);
        CHECK(result.deliveryState == static_cast<uint32_t>(maplesu::su_auth::Delivery::Open));
        CHECK(!kernel_module::owner_management.uncertain);
        CHECK(reply.completed && reply.command == MAPLESU_REQUEST_UID_COMMIT);
        CHECK(!reply.status && reply.result == revision);
        CHECK(reply.effects == (MAPLESU_EFFECT_COMMITTED | MAPLESU_EFFECT_REFERENCE_DROPPED));
        CHECK(commands.front() == MAPLESU_REQUEST_SESSION_OPEN && commands.back() == MAPLESU_REQUEST_UID_READBACK);
        CHECK(kernel_module::uid_readback_diagnostic.phase == kernel_module::RequestUidReadbackPhase::Complete);
        CHECK(kernel_module::uid_readback_diagnostic.revision == revision);
        CHECK(kernel_module::uid_readback_diagnostic.reply.command == MAPLESU_REQUEST_UID_READBACK);
    } else {
        CHECK(error != KModErr::OK);
        CHECK(result.deliveryState != static_cast<uint32_t>(maplesu::su_auth::Delivery::Open));
        if (scenario == "binding-change-wait" || scenario == "session-reopened-wait") {
            const unsigned pending = scenario == "session-reopened-wait" ? 2 : 1;
            CHECK(error == KModErr::ERR_MODULE_ROOT_KEY && commits == pending && waits == pending && !reads);
            CHECK(errno == ESTALE);
            CHECK(reply.completed && reply.command == MAPLESU_REQUEST_UID_COMMIT && reply.status == -EINPROGRESS);
            CHECK(reply.effects == (MAPLESU_EFFECT_ALLOCATED | MAPLESU_EFFECT_PENDING));
            CHECK(commit_statuses == std::vector<int32_t>(pending, -EINPROGRESS));
            CHECK(commit_effects[0] == (MAPLESU_EFFECT_ALLOCATED | MAPLESU_EFFECT_PENDING));
        } else if (scenario == "identity-after-completion") {
            CHECK(error == KModErr::ERR_MODULE_ROOT_KEY && commits == 1 && !waits && !reads);
            CHECK(reply.completed && reply.status == -EINPROGRESS);
            CHECK(reply.effects == (MAPLESU_EFFECT_ALLOCATED | MAPLESU_EFFECT_PENDING));
            CHECK(kernel_module::owner_management.uncertain);
        } else if (scenario == "unknown" || scenario == "pending-then-unknown") {
            CHECK(commits == (scenario == "unknown" ? 1U : 2U));
            CHECK(waits == (scenario == "unknown" ? 0U : 1U) && !reads);
            CHECK(!reply.completed && kernel_module::owner_management.uncertain);
            const unsigned before = commits;
            maplesu::su_auth::ResultV1 again(maplesu::su_auth::Operation::Add);
            CHECK(maplesu::su_auth::detail::owner_runtime_sync(target_uid, "dev.fixture.app", true, again) != KModErr::OK);
            CHECK(commits == before && !reads); // Explicit later call also respects the uncertain session.
        } else if (scenario == "readback-revision-mismatch" || scenario == "readback-error") {
            CHECK(commits == 2 && waits == 1 && reads == 1);
            CHECK(reply.completed && reply.command == MAPLESU_REQUEST_UID_COMMIT && !reply.status && reply.result == revision);
            CHECK(result.primaryPhase == static_cast<uint32_t>(maplesu::su_auth::Phase::WriterTableVerify));
            if (scenario == "readback-error") CHECK(errno == EACCES);
            else CHECK(errno == EPROTO && kernel_module::owner_management.uncertain);
        } else CHECK(false);
    }
    std::printf("PASS %s checks=%u opens=%u closes=%u commits=%u reads=%u waits=%u error=%lld rawCompleted=%u rawStatus=%d effects=%u errno=%d\n",
        scenario.c_str(), checks, opens, closes, commits, reads, waits, static_cast<long long>(to_num(error)),
        reply.completed, reply.status, reply.effects, errno);
}
