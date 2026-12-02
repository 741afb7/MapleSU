// SPDX-License-Identifier: GPL-3.0-only
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#undef assert
#define assert(value) do { if (!(value)) { fprintf(stderr, "line=%d failed: %s\n", __LINE__, #value); exit(1); } } while (0)

typedef uint32_t u32;
typedef uint64_t u64;
typedef uintptr_t uptr;
#define ESTALE 116
#define READ_ONCE(value) (value)
#define PF_EXITING 1
#define MSU_DYN_FIELD(value, type, field) ((value)->field)
#define __kuid_val(value) (value)
#define raw_spin_lock_irqsave(lock, flags) ((void)(lock), (flags) = 0)
#define raw_spin_unlock_irqrestore(lock, flags) ((void)(lock), (void)(flags))
#define MAPLESU_REQUEST_SELECTOR_FLAG 0x7e
#define MAPLESU_REQUEST_SELECTOR_SUB 0x7f
struct cred { u32 usage, uid, gid, suid, sgid, euid, egid; unsigned refs; };
struct task_struct { void *mm; u64 self_exec_id; unsigned flags, refs; };
struct msu_runtime_service { unsigned kind; bool live; };
struct msu_installation_helper_lease { bool live; };
struct msu_manager_owner { bool bound; u32 uid, epoch; };
struct msu_management_session {
    struct task_struct *task;
    void *mm;
    u64 exec_id;
    const struct cred *original, *active;
    struct msu_installation_helper_lease *helper;
    struct msu_runtime_service *service;
    void *legacy_gateway;
    u32 principal_uid, epoch;
    bool attached, legacy_active, root, legacy_compat_enabled, legacy_packet;
    unsigned operation;
};
struct msu_legacy_resource_authority { u32 principal_uid, epoch; };
enum { MSU_RUNTIME_SERVICE_EARLY_HELPER = 2 };
static struct task_struct task, other_task, *current;
static struct cred original, slots[8], unknown;
static unsigned slot;
static const struct cred *active_cred, *real_cred;
static int init_user_ns, private_ns, native_legacy_gate, native_legacy_packet_lock;
static void *user_ns;
static struct msu_manager_owner owner;
static struct { bool ready; struct msu_manager_owner *owner; } management;
static struct msu_management_session session, *current_session;
static struct {
    struct task_struct *task;
    void *lease;
    struct msu_legacy_resource_authority authority;
} native_legacy_packet;
static unsigned dispatches, retired, releases;
static int clone_error;
static bool cancel_dispatch, euid_probe;
static u32 probe_value = UINT32_C(3822688464), requested_uid;
static u64 last_reply;
static bool msu_management_sleepable(void) { return true; }
static bool msu_dynamic_current_user_ns_is_init(void) { return user_ns == &init_user_ns; }
static void *msu_dynamic_current_user_ns(void) { return user_ns; }
static u32 msu_dynamic_current_uid(void) { return active_cred->uid; }
static u32 msu_dynamic_current_euid(void) { return active_cred->euid; }
static const struct cred *msu_dynamic_current_cred(void) { return active_cred; }
static const struct cred *msu_dynamic_current_real_cred(void) { return real_cred; }
static const struct cred *msu_dynamic_get_current_cred(void)
{ ++((struct cred *)active_cred)->refs; return active_cred; }
static void msu_dynamic_put_cred(const struct cred *cred)
{ assert(cred && cred->refs); --((struct cred *)cred)->refs; }
static void msu_dynamic_get_task_struct(struct task_struct *value) { ++value->refs; }
static struct msu_management_session *msu_management_get(u64 id)
{ (void)id; return current_session; }
static void msu_management_put(struct msu_management_session *value) { (void)value; }
static void mutex_lock(unsigned *lock) { (void)lock; }
static void mutex_unlock(unsigned *lock) { (void)lock; }
static void msu_management_retire(struct msu_management_session *value)
{ value->attached = false; ++retired; }
static bool msu_runtime_service_live(struct msu_runtime_service *value) { return value && value->live; }
static int msu_installation_helper_validate(struct msu_installation_helper_lease *value)
{ return value->live ? 0 : -ESTALE; }
static u32 msu_manager_owner_epoch(struct msu_manager_owner *value) { return value->epoch; }
static bool msu_manager_owner_allowed(struct msu_manager_owner *value, u32 uid, u32 *epoch)
{
    *epoch = value->epoch;
    return value->bound && value->uid == uid && active_cred->uid == uid;
}
static const struct cred *override_creds(const struct cred *next)
{ const struct cred *old = active_cred; active_cred = next; return old; }
static void revert_creds(const struct cred *previous) { active_cred = previous; }
#include "legacy_management.inc"

static int down_interruptible(int *gate) { (void)gate; return 0; }
static int private_cred(void)
{
    if (clone_error) return clone_error;
    assert(slot < 8);
    slots[slot] = *active_cred;
    slots[slot].refs = 1;
    active_cred = real_cred = &slots[slot++];
    return 0;
}
static void reply(u64 value)
{
    struct cred *cred = (struct cred *)active_cred;
    cred->suid = (u32)value;
    cred->sgid = (u32)(value >> 32);
    last_reply = value;
}
static u64 msu_sdk_le(const unsigned char *data, unsigned count)
{ u64 value = 0; for (unsigned n = 0; n < count; ++n) value |= (u64)data[n] << (8 * n); return value; }
static long request_v2(uintptr_t user) { (void)user; assert(!"unexpected typed request"); return -1; }
static u64 dispatch(unsigned char *packet)
{
    assert(packet[66] == 0x33);
    ++dispatches;
    const u32 previous = euid_probe ? active_cred->euid : active_cred->uid;
    // Frozen520 first candidate is offset 4: store random, return old word.
    if (euid_probe) ((struct cred *)active_cred)->euid = requested_uid;
    else ((struct cred *)active_cred)->uid = requested_uid;
    if (cancel_dispatch) session.attached = false;
    return previous;
}
static void native_legacy_packet_release(void)
{
    assert(current->refs);
    --current->refs;
    memset(&native_legacy_packet, 0, sizeof native_legacy_packet);
    ++releases;
}
#include "legacy_producer.inc"

static void reset(bool root)
{
    memset(&session, 0, sizeof session);
    memset(slots, 0, sizeof slots);
    slot = dispatches = retired = releases = 0;
    task = (struct task_struct){ .mm = &task, .self_exec_id = 9, .refs = 1 };
    other_task = (struct task_struct){ .mm = &other_task, .self_exec_id = 9, .refs = 1 };
    current = &task;
    original = (struct cred){ .uid = root ? 0 : 10498, .euid = root ? 0 : 10498, .refs = 1 };
    slots[slot++] = (struct cred){ .refs = 2 };
    active_cred = real_cred = &slots[0];
    user_ns = &init_user_ns;
    owner = (struct msu_manager_owner){ .bound = true, .uid = original.uid, .epoch = 7 };
    management.ready = true;
    management.owner = &owner;
    session = (struct msu_management_session){ .task = current, .mm = current->mm,
        .exec_id = current->self_exec_id, .original = &original, .active = active_cred,
        .principal_uid = original.uid, .epoch = root ? 1 : owner.epoch,
        .attached = true, .root = root, .legacy_compat_enabled = true };
    current_session = &session;
    clone_error = 0;
    cancel_dispatch = euid_probe = false;
    last_reply = 0;
}
static long raw(u32 uid)
{
    unsigned char packet[85] = {0};
    packet[66] = 0x33;
    requested_uid = uid;
    return native_legacy_request(packet);
}
static void probe(void)
{
    const long result = raw(probe_value);
    printf("probe status=%ld uid=%u euid=%u suid=%u sgid=%u dispatches=%u\n",
        result, active_cred->uid, active_cred->euid, active_cred->suid, active_cred->sgid, dispatches);
    fflush(stdout);
    assert(result == -ENOENT && active_cred->uid == probe_value && last_reply == 0);
    assert(session.attached && !session.legacy_packet && session.active == active_cred);
}
int main(int argc, char **argv)
{
    assert(argc == 2);
    const char *name = argv[1];
    const bool owner_case = !strcmp(name, "probe-restore-owner") || !strncmp(name, "owner-", 6);
    reset(!owner_case);
    if (!strncmp(name, "probe-restore-", 14) || !strcmp(name, "euid-probe-restore")) {
        euid_probe = !strcmp(name, "euid-probe-restore");
        const long first = raw(probe_value);
        const u32 probed_uid = euid_probe ? active_cred->euid : active_cred->uid;
        const long restored = raw(0);
        printf("probe=%ld probedUid=%u restore=%ld finalUid=%u euid=%u reply=%llu dispatches=%u\n",
            first, probed_uid, restored, active_cred->uid, active_cred->euid,
            (unsigned long long)last_reply, dispatches);
        assert(first == -ENOENT && probed_uid == probe_value && restored == -ENOENT &&
            !active_cred->uid && !active_cred->euid && last_reply == probe_value);
        assert(dispatches == 2 && session.attached && session.active == active_cred);
        assert(session.principal_uid == original.uid && session.epoch == (owner_case ? 7 : 1));
    } else if (!strcmp(name, "unchanged-clone")) {
        assert(raw(0) == -ENOENT && raw(0) == -ENOENT);
        assert(dispatches == 2 && session.active == active_cred);
    } else if (!strcmp(name, "key-only-nonroot")) {
        current_session = NULL;
        ((struct cred *)active_cred)->uid = 10533;
        assert(raw(0) == -EPERM && !dispatches && active_cred->uid == 10533);
    } else if (!strcmp(name, "root-no-session")) {
        current_session = NULL;
        assert(raw(0) == -ENOENT && dispatches == 1);
    } else if (!strcmp(name, "allocation-failed")) {
        clone_error = -ENOMEM;
        assert(raw(0) == -ENOMEM && !dispatches && !session.legacy_packet);
    } else if (!strcmp(name, "compat-disabled") || !strcmp(name, "helper-session")) {
        session.legacy_compat_enabled = false;
        if (!strcmp(name, "helper-session")) session.helper = (void *)&task;
        assert(raw(0) < 0 && !dispatches && !session.legacy_packet);
    } else if (!strcmp(name, "gateway-nonroot")) {
        session.legacy_gateway = &task;
        ((struct cred *)active_cred)->uid = probe_value;
        assert(raw(0) == -EPERM && !dispatches);
    } else if (!strcmp(name, "cancel-during-dispatch")) {
        cancel_dispatch = true;
        assert(raw(probe_value) == -ESTALE && dispatches == 1);
        assert(last_reply == (u64)-19999 && !session.legacy_packet);
        assert(raw(0) == -ESTALE && dispatches == 1);
    } else if (!strcmp(name, "packet-private-userns")) {
        session.legacy_packet = true;
        user_ns = &private_ns;
        assert(msu_management_check(&session) == -ESTALE && !session.attached && !dispatches);
        session.legacy_packet = false;
    } else {
        probe();
        if (!strcmp(name, "typed-outside-packet")) {
            assert(msu_management_check(&session) == -ESTALE && !session.attached);
            assert(!session.legacy_packet && dispatches == 1);
            return 0;
        }
        if (!strcmp(name, "unknown-cred")) {
            unknown = *active_cred; active_cred = real_cred = &unknown;
        } else if (!strcmp(name, "different-task")) current = &other_task;
        else if (!strcmp(name, "different-mm")) current->mm = &other_task;
        else if (!strcmp(name, "exec-changed")) ++current->self_exec_id;
        else if (!strcmp(name, "cancelled")) session.attached = false;
        else if (!strcmp(name, "owner-revoked")) ++owner.epoch;
        else if (!strcmp(name, "owner-rebound")) owner.uid = 10533;
        else if (!strcmp(name, "overridden-cred")) real_cred = &unknown;
        else if (!strcmp(name, "generation-stopped")) management.ready = false;
        else if (!strcmp(name, "private-userns")) user_ns = &private_ns;
        else assert(!"unknown case");
        assert(raw(0) < 0 && dispatches == 1 && active_cred->uid == probe_value);
        assert(!session.legacy_packet);
    }
    printf("case=%s passed dispatches=%u retired=%u releases=%u\n", name, dispatches, retired, releases);
    return 0;
}
