// Execute the production sync and readback bodies at the typed gateway seam.
#include "maplesu_request_private.h"
#include "su_uid_profile_private.h"
#include "su_uid_copies.h"
#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <new>
#include <time.h>
#ifndef ESTALE
#define ESTALE 116
#endif
#ifndef EOPNOTSUPP
#define EOPNOTSUPP 95
#endif
#undef EINPROGRESS
#define EINPROGRESS 115
#undef ETIMEDOUT
#define ETIMEDOUT 110

namespace {
std::string scenario;
int syncs=0, reads=0, waits=0;
int captures=0, matches=0;
uint64_t lifetime_session=91, lifetime_auth=5;
int64_t now=10, budget=0, last_pause=0;
kernel_module::RequestManagementReply reply;
#define CHECK(value) do { if (!(value)) { std::fprintf(stderr,"FAIL %s:%d %s errno=%d syncs=%d reads=%d waits=%d\n",scenario.c_str(),__LINE__,#value,errno,syncs,reads,waits); std::exit(1); } } while (0)
int fixture_clock(int, timespec* value) { value->tv_sec=now/1000000000; value->tv_nsec=now%1000000000; return 0; }
}
extern "C" int64_t maplesu_request_operation_deadline_nanos() noexcept { return budget; }
#define clock_gettime fixture_clock
#include "deadline-production.inc"
#undef clock_gettime
static int ppoll(void*, unsigned count, const timespec* timeout, const void*) {
    CHECK(!count && timeout); ++waits;
    last_pause=int64_t(timeout->tv_sec)*1000000000+timeout->tv_nsec;
    CHECK(last_pause>0 && last_pause<=1000000);
    if (scenario=="interrupted") { errno=EINTR; return -1; }
    if (scenario=="wait-error") { errno=EIO; return -1; }
    now+=last_pause;
    if (scenario=="binding-change-wait") lifetime_auth+=4;
    if (scenario=="session-change-wait" && waits==2) ++lifetime_session;
    return 0;
}
namespace kernel_module {
RequestManagementReply maplesu_request_management_reply() { return reply; }
CleanupReceiptScope::CleanupReceiptScope() noexcept : saved_errno_(errno), saved_process_(1), saved_reply_(reply) {}
CleanupReceiptScope::~CleanupReceiptScope() noexcept { reply=saved_reply_;errno=saved_errno_; }
bool maplesu_request_owner_lifetime_capture(RequestOwnerLifetimeToken& token) {
    ++captures;token={};
    if (scenario=="lifetime-capture-failed") return false;
    token.session_=lifetime_session;token.binding_.auth_state=lifetime_auth;
    return true;
}
bool maplesu_request_owner_lifetime_matches(const RequestOwnerLifetimeToken& token) {
    ++matches;
    return token.session_==lifetime_session && token.binding_.auth_state==lifetime_auth;
}
KModErr maplesu_request_owner_runtime_uid_sync(uint32_t uid) {
    CHECK(uid==((scenario=="refresh-all" || scenario=="refresh-all-empty")?0U:110499U)); ++syncs;
    reply={}; reply.completed=true;reply.command=MAPLESU_REQUEST_UID_COMMIT;
    const int pending_count=(scenario=="repeated" || scenario=="unbounded" || scenario=="session-change-wait")?3:1;
    if (scenario=="success" || syncs>pending_count) {
        if (scenario=="then-unknown") { reply={};errno=EIO;return KModErr::ERR_MODULE_TEST_CHANNEL; }
        if (scenario=="then-error") { reply.status=-EIO;errno=EIO;return KModErr::ERR_MODULE_TEST_CHANNEL; }
        if (scenario=="scope-stale") { reply.status=-ESTALE;errno=ESTALE;return KModErr::ERR_MODULE_ROOT_KEY; }
        reply.effects=MAPLESU_EFFECT_COMMITTED|MAPLESU_EFFECT_REFERENCE_DROPPED;
        reply.result=17;return KModErr::OK;
    }
    reply.status=-EINPROGRESS;reply.effects=MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_ALLOCATED;
    if (scenario=="unknown") reply={};
    if (scenario=="uncompleted") reply.completed=false;
    if (scenario=="wrong-command") reply.command=MAPLESU_REQUEST_INSTALLATION_STATE;
    if (scenario=="no-pending") reply.effects=0;
    if (scenario=="closed") reply.effects|=MAPLESU_EFFECT_SESSION_CLOSED;
    if (scenario=="quarantined") reply.effects|=MAPLESU_EFFECT_QUARANTINED;
    if (scenario=="committed-pending") { reply.effects|=MAPLESU_EFFECT_COMMITTED|MAPLESU_EFFECT_REFERENCE_DROPPED;reply.result=16; }
    if (scenario=="native-error") reply.status=-EIO;
    if (scenario=="again") reply.status=-EAGAIN;
    errno=reply.status<0?-reply.status:EIO;
    if (scenario=="binding-changed-after-completion") return KModErr::ERR_MODULE_ROOT_KEY;
    return KModErr::ERR_MODULE_TEST_CHANNEL;
}
KModErr maplesu_request_owner_runtime_uid_readback(uint64_t revision,
    maplesu_uid_metadata_v3& metadata,maplesu_uid_record_v3* rows,uint32_t capacity) {
    CHECK(revision==17 && capacity==MAPLESU_UID_SNAPSHOT_MAX_RECORDS); ++reads;
    reply={};reply.command=MAPLESU_REQUEST_UID_READBACK;reply.completed=true;
    if (scenario=="readback-error") { errno=EACCES;reply.status=-EACCES;return KModErr::ERR_MODULE_TEST_CHANNEL; }
    metadata.count=(scenario=="missing" || scenario=="refresh-all-empty")?0:1;
    rows[0].full_uid=110499;rows[0].decision=scenario=="decision-mismatch"?0:1;
    std::strcpy(rows[0].package,scenario=="package-mismatch"?"other.app":"dev.fixture.app");
    if (scenario=="empty-package") rows[0].package[0]=0;
    return KModErr::OK;
}
}
#include "owner-runtime-production.inc"
int main(int argc,char** argv) {
    CHECK(argc==2);scenario=argv[1];
    if (scenario=="expired") budget=now;
    else if (scenario=="deadline") budget=now+500000;
    else if (scenario!="unbounded") budget=now+10000000;
    const auto original_budget=budget;
    maplesu::su_auth::ResultV1 result(maplesu::su_auth::Operation::Add);
    const bool all=scenario=="refresh-all" || scenario=="refresh-all-empty";
    const auto code=maplesu::su_auth::detail::owner_runtime_sync(all?0:110499,all?nullptr:"dev.fixture.app",true,result);
    CHECK(budget==original_budget);
    CHECK(result.commitState==static_cast<uint32_t>(maplesu::su_auth::Commit::Unknown));
    const bool succeeds=scenario=="success" || scenario=="pending" || scenario=="repeated" ||
        scenario=="unbounded" || scenario=="committed-pending" || all;
    if (succeeds) {
        CHECK(code==KModErr::OK && reads==1);
        CHECK(result.deliveryState==static_cast<uint32_t>(maplesu::su_auth::Delivery::Open));
        CHECK(reply.command==MAPLESU_REQUEST_UID_COMMIT && reply.completed && !reply.status && reply.result==17);
        const int expected=scenario=="success"?1:(scenario=="repeated"||scenario=="unbounded")?4:2;
        CHECK(syncs==expected && waits==expected-1);
        CHECK(captures==(scenario=="success"?0:1) && matches==waits);
    } else {
        CHECK(code!=KModErr::OK && result.deliveryState!=static_cast<uint32_t>(maplesu::su_auth::Delivery::Open));
        const bool read_failure=scenario=="readback-error" || scenario=="missing" || scenario=="decision-mismatch" ||
            scenario=="package-mismatch" || scenario=="empty-package";
        const bool continuation_failure=scenario=="then-unknown" || scenario=="then-error" || scenario=="scope-stale";
        CHECK(syncs==(read_failure || continuation_failure || scenario=="session-change-wait" ? 2:1));
        CHECK(reads==(read_failure?1:0));
        if (read_failure) CHECK(reply.command==MAPLESU_REQUEST_UID_COMMIT && !reply.status && reply.result==17);
        if (scenario=="expired" || scenario=="deadline") CHECK(errno==ETIMEDOUT && reply.status==-EINPROGRESS);
        if (scenario=="scope-stale") CHECK(errno==ESTALE && reply.status==-ESTALE && waits==1);
        if (scenario=="binding-changed-after-completion") CHECK(code==KModErr::ERR_MODULE_ROOT_KEY && !waits && reply.completed && reply.status==-EINPROGRESS);
        if (scenario=="binding-change-wait" || scenario=="session-change-wait" || scenario=="lifetime-capture-failed") {
            CHECK(code==KModErr::ERR_MODULE_ROOT_KEY && errno==ESTALE && captures==1);
            CHECK(reply.completed && reply.command==MAPLESU_REQUEST_UID_COMMIT && reply.status==-EINPROGRESS);
            CHECK(reply.effects==(MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_ALLOCATED));
            CHECK(waits==(scenario=="lifetime-capture-failed"?0:scenario=="binding-change-wait"?1:2));
        }
        if (scenario=="interrupted") CHECK(errno==EINTR && waits==1 && reply.status==-EINPROGRESS);
        if (scenario=="wait-error") CHECK(errno==EIO && waits==1 && reply.status==-EINPROGRESS);
        if (scenario=="deadline") CHECK(waits==1 && last_pause==500000);
        if (scenario=="expired") CHECK(!waits);
        if (scenario=="unknown" || scenario=="uncompleted" || scenario=="wrong-command" ||
            scenario=="no-pending" || scenario=="closed" || scenario=="quarantined" ||
            scenario=="native-error" || scenario=="again") CHECK(!waits && !captures && !matches);
    }
    std::printf("PASS %s syncs=%d reads=%d waits=%d captures=%d matches=%d rawStatus=%d effects=%u errno=%d\n",scenario.c_str(),syncs,reads,waits,captures,matches,reply.status,reply.effects,errno);
}
