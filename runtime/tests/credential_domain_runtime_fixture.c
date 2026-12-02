/* SPDX-License-Identifier: GPL-3.0-only */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint32_t u32;
typedef int32_t s32;
typedef uint64_t u64;
#undef EINVAL
#undef EPERM
#undef ENOENT
#undef EFAULT
#undef EOPNOTSUPP
#undef EPROTO
#undef EAGAIN
#define EINVAL 22
#define EPERM 1
#define ENOENT 2
#define EFAULT 14
#define EOPNOTSUPP 95
#define EPROTO 71
#define EAGAIN 11
#define LINUX_VERSION_CODE ((6U << 16) | (6U << 8))
#define MSU_CRED_PROFILE_DOMAIN_BYTES 64U
#define READ_ONCE(value) (value)
#define WRITE_ONCE(value, next) ((value) = (next))
#define smp_load_acquire(pointer) (*(pointer))
#define smp_store_release(pointer, value) (*(pointer) = (value))
#define ARRAY_SIZE(value) (sizeof(value) / sizeof((value)[0]))

struct cred { void *security; unsigned char padding[16]; void *live_security; };
struct task_security_struct { u32 osid, sid, exec_sid, create_sid, keycreate_sid, sockcreate_sid; };
struct lsm_blob_sizes { int lbs_cred; unsigned char padding[28]; };
static struct lsm_blob_sizes selinux_blob_sizes;
struct msu_runtime_btf_field { u32 offset, bytes, owner_bytes, kind, type_id; };
static struct cred prepared, current_object, real_object;
union aligned_blob { uintptr_t alignment; unsigned char bytes[128]; };
static union aligned_blob prepared_blob, current_blob, real_blob, prepared_native, current_native, real_native, sizes;
static unsigned char before[6][128];
static int facts_mode, resolver_error, resolver_calls, query_calls, read_calls, data_error;
static bool resolver_max_domain;
static bool layout_ready, fallback_type;
static u32 resolved_sid;
static int live_lbs;
static const u32 live_offsets[] = {0, 12, 20, 28, 44, 56};
enum { FACT_OK, FACT_MISSING, FACT_MISSING_TYPES, FACT_WIDTH, FACT_KIND, FACT_OVERLAP,
       FACT_OSID_ALIAS, FACT_EXEC_ALIAS, FACT_OWNER, FACT_ALIGNMENT, FACT_BOUNDS, FACT_LBS };

static const struct cred *current_cred(void) { return &current_object; }
static const struct cred *current_real_cred(void) { return &real_object; }
static const struct cred *msu_dynamic_current_cred(void) { return &current_object; }
static const struct cred *msu_dynamic_current_real_cred(void) { return &real_object; }
static bool msu_runtime_layout_ready(void) { return layout_ready; }
#define MSU_DYN_FIELD(object, type, member) \
    (*(__typeof__(((struct type *)0)->member) *)((char *)(object) + offsetof(struct cred, live_security)))
static struct task_security_struct *selinux_cred(const struct cred *cred)
{ return (void *)((char *)cred->security + selinux_blob_sizes.lbs_cred); }

static int security_secctx_to_secid(const char *domain, u32 length, u32 *sid)
{
    resolver_calls++;
    if (resolver_max_domain) {
        u32 i;
        if (length != 63) return -EINVAL;
        for (i = 0; i < length; ++i) if (domain[i] != 'x') return -EINVAL;
    } else if (length != 10 || memcmp(domain, "u:r:ksu:s0", 10)) return -EINVAL;
    if (resolver_error) return resolver_error;
    *sid = resolved_sid;
    return 0;
}

static int msu_runtime_facts_field(const char *owner, const char *member,
    struct msu_runtime_btf_field *field)
{
    static const char *const names[] = {"osid", "sid", "exec_sid", "create_sid", "keycreate_sid", "sockcreate_sid"};
    u32 i;
    query_calls++;
    if (!strcmp(owner, "lsm_blob_sizes") && !strcmp(member, "lbs_cred")) {
        *field = (struct msu_runtime_btf_field){12, 4, 32, 1, 1};
        if (facts_mode == FACT_LBS) field->kind = 2;
        return 0;
    }
    if (strcmp(owner, "task_security_struct") && strcmp(owner, "cred_security_struct")) return -ENOENT;
    if (facts_mode == FACT_MISSING_TYPES || (fallback_type && !strcmp(owner, "task_security_struct"))) return -ENOENT;
    for (i = 0; i < ARRAY_SIZE(names); ++i) if (!strcmp(member, names[i])) {
        *field = (struct msu_runtime_btf_field){live_offsets[i], 4, 64, 1, 1};
        if (i != 3) return 0;
        if (facts_mode == FACT_MISSING) return -ENOENT;
        if (facts_mode == FACT_WIDTH) field->bytes = 8;
        if (facts_mode == FACT_KIND) field->kind = 2;
        if (facts_mode == FACT_OVERLAP) field->offset = live_offsets[1];
        if (facts_mode == FACT_OSID_ALIAS) field->offset = live_offsets[0];
        if (facts_mode == FACT_EXEC_ALIAS) field->offset = live_offsets[2];
        if (facts_mode == FACT_OWNER) field->owner_bytes = 80;
        if (facts_mode == FACT_ALIGNMENT) field->offset++;
        if (facts_mode == FACT_BOUNDS) field->offset = field->owner_bytes;
        return 0;
    }
    return -ENOENT;
}

static int msu_init_bridge_lookup_size(const char *name, uintptr_t *address, uintptr_t *bytes)
{
    if (strcmp(name, "selinux_blob_sizes") || data_error == 1) return -ENOENT;
    *address = (uintptr_t)sizes.bytes;
    *bytes = data_error == 2 ? 8 : 32;
    return 0;
}

static int copy_from_kernel_nofault(void *destination, const void *source, size_t bytes)
{
    read_calls++;
    if (data_error == 3) return -EFAULT;
    memcpy(destination, source, bytes);
    return 0;
}

#include "credential_domain_under_test.inc"

#define CHECK(expression) do { if (!(expression)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #expression); return 1; } } while (0)
static u32 get_live(unsigned int field)
{ u32 value; memcpy(&value, prepared_blob.bytes + live_lbs + live_offsets[field], 4); return value; }
static void remember(void)
{
    memcpy(before[0], prepared_blob.bytes, 128); memcpy(before[1], current_blob.bytes, 128);
    memcpy(before[2], real_blob.bytes, 128); memcpy(before[3], prepared_native.bytes, 128);
    memcpy(before[4], current_native.bytes, 128); memcpy(before[5], real_native.bytes, 128);
}
static int unchanged(void)
{
    return !memcmp(before[0], prepared_blob.bytes, 128) && !memcmp(before[1], current_blob.bytes, 128) &&
        !memcmp(before[2], real_blob.bytes, 128) && !memcmp(before[3], prepared_native.bytes, 128) &&
        !memcmp(before[4], current_native.bytes, 128) && !memcmp(before[5], real_native.bytes, 128);
}
static void reset(void)
{
    unsigned int i;
    memset(&prepared_blob, 0xa5, sizeof(prepared_blob)); memset(&current_blob, 0xb6, sizeof(current_blob));
    memset(&real_blob, 0xc7, sizeof(real_blob)); memset(&prepared_native, 0xd8, sizeof(prepared_native));
    memset(&current_native, 0xe9, sizeof(current_native)); memset(&real_native, 0xfa, sizeof(real_native));
    memset(&sizes, 0, sizeof(sizes));
    prepared = (struct cred){.security = prepared_native.bytes, .live_security = prepared_blob.bytes};
    current_object = (struct cred){.security = current_native.bytes, .live_security = current_blob.bytes};
    real_object = (struct cred){.security = real_native.bytes, .live_security = real_blob.bytes};
    layout_ready = true; fallback_type = false; facts_mode = FACT_OK; data_error = 0;
    resolver_max_domain = false;
    resolver_error = 0; resolver_calls = query_calls = read_calls = 0; resolved_sid = 4001; live_lbs = 16;
    memcpy(sizes.bytes + 12, &live_lbs, sizeof(live_lbs));
    for (i = 0; i < ARRAY_SIZE(live_offsets); ++i) {
        u32 value = 31 + i * 10;
        memcpy(prepared_blob.bytes + live_lbs + live_offsets[i], &value, 4);
    }
    remember();
}

static int format_cases(void)
{
    char domain[65];
    memset(domain, 'x', sizeof(domain));
    CHECK(msu_credential_domain_prepare(NULL, "", 0) == -EINVAL);
    CHECK(msu_credential_domain_prepare(&prepared, NULL, 0) == -EINVAL);
    CHECK(msu_credential_domain_prepare(&prepared, domain, 64) == -EINVAL);
    CHECK(msu_credential_domain_prepare(&prepared, domain, 10) == -EINVAL);
    domain[10] = 0; domain[3] = 0;
    CHECK(msu_credential_domain_prepare(&prepared, domain, 10) == -EINVAL);
    CHECK(!resolver_calls && !query_calls && !read_calls && unchanged());
    return 0;
}

int main(int argc, char **argv)
{
    const char *name = argc == 2 ? argv[1] : "";
    struct cred *target = &prepared;
    int result, expected = 0;
    reset();
    if (!strcmp(name, "format")) return format_cases();
    if (!strcmp(name, "empty")) {
        layout_ready = false;
        CHECK(msu_credential_domain_prepare(&prepared, "", 0) == 0);
        CHECK(!resolver_calls && !query_calls && !read_calls && unchanged());
        return 0;
    }
#if !MSU_MANAGEMENT_PROFILE_DOMAIN_VERIFIED || !defined(CONFIG_SECURITY_SELINUX)
    CHECK(!strcmp(name, "closed"));
    CHECK(msu_credential_domain_init() == -EOPNOTSUPP);
    CHECK(msu_credential_domain_supported() == -EOPNOTSUPP);
    CHECK(msu_credential_domain_prepare(&prepared, "u:r:ksu:s0", 10) == -EOPNOTSUPP);
    CHECK(!resolver_calls && !query_calls && !read_calls && unchanged());
    return 0;
#else
    if (!strcmp(name, "uninitialized")) {
        CHECK(msu_credential_domain_supported() == -EOPNOTSUPP);
        CHECK(msu_credential_domain_prepare(&prepared, "u:r:ksu:s0", 10) == -EOPNOTSUPP);
        CHECK(!resolver_calls && unchanged());
        return 0;
    }
    if (!strcmp(name, "fallback")) fallback_type = true;
    if (!strcmp(name, "zero-lbs")) {
        unsigned int i;
        live_lbs = 0; memcpy(sizes.bytes + 12, &live_lbs, 4);
        for (i = 0; i < ARRAY_SIZE(live_offsets); ++i) {
            u32 value = 31 + i * 10; memcpy(prepared_blob.bytes + live_offsets[i], &value, 4);
        }
        remember();
    }
    if (!strcmp(name, "missing-field")) facts_mode = FACT_MISSING;
    if (!strcmp(name, "missing-types")) facts_mode = FACT_MISSING_TYPES;
    if (!strcmp(name, "wrong-width")) facts_mode = FACT_WIDTH;
    if (!strcmp(name, "wrong-kind")) facts_mode = FACT_KIND;
    if (!strcmp(name, "overlap")) facts_mode = FACT_OVERLAP;
    if (!strcmp(name, "osid-alias")) facts_mode = FACT_OSID_ALIAS;
    if (!strcmp(name, "exec-alias")) facts_mode = FACT_EXEC_ALIAS;
    if (!strcmp(name, "owner-mismatch")) facts_mode = FACT_OWNER;
    if (!strcmp(name, "unaligned")) facts_mode = FACT_ALIGNMENT;
    if (!strcmp(name, "out-of-bounds")) facts_mode = FACT_BOUNDS;
    if (!strcmp(name, "negative-lbs")) { int negative = -4; memcpy(sizes.bytes + 12, &negative, 4); }
    if (!strcmp(name, "unaligned-lbs")) { int unaligned = 3; memcpy(sizes.bytes + 12, &unaligned, 4); }
    if (!strcmp(name, "invalid-lbs-field")) facts_mode = FACT_LBS;
    if (!strcmp(name, "missing-symbol")) data_error = 1;
    if (!strcmp(name, "short-symbol")) data_error = 2;
    if (!strcmp(name, "read-error")) data_error = 3;
    if (!strcmp(name, "runtime-not-ready")) layout_ready = false;
    result = msu_credential_domain_init();
    if (facts_mode || data_error || !layout_ready || !strcmp(name, "negative-lbs") || !strcmp(name, "unaligned-lbs")) {
        CHECK(result < 0);
        CHECK(msu_credential_domain_supported() == -EOPNOTSUPP);
        CHECK(msu_credential_domain_prepare(&prepared, "u:r:ksu:s0", 10) == -EOPNOTSUPP);
        CHECK(!resolver_calls && unchanged());
        return 0;
    }
    CHECK(result == 0 && msu_credential_domain_supported() == 0);
    if (!strcmp(name, "layout-lost")) {
        layout_ready = false;
        CHECK(msu_credential_domain_supported() == -EOPNOTSUPP);
        CHECK(msu_credential_domain_prepare(&prepared, "u:r:ksu:s0", 10) == -EOPNOTSUPP);
        CHECK(!resolver_calls && unchanged());
        return 0;
    }
    if (!strcmp(name, "reinit-failure")) {
        facts_mode = FACT_MISSING;
        CHECK(msu_credential_domain_init() < 0);
        CHECK(msu_credential_domain_supported() == -EOPNOTSUPP);
        CHECK(msu_credential_domain_prepare(&prepared, "u:r:ksu:s0", 10) == -EOPNOTSUPP);
        CHECK(!resolver_calls && unchanged());
        return 0;
    }
    if (!strcmp(name, "current")) { target = &current_object; expected = -EPERM; }
    if (!strcmp(name, "real-current")) { target = &real_object; expected = -EPERM; }
    if (!strcmp(name, "shared-current")) { prepared.live_security = current_blob.bytes; expected = -EINVAL; }
    if (!strcmp(name, "shared-real")) { prepared.live_security = real_blob.bytes; expected = -EINVAL; }
    if (!strcmp(name, "null-blob")) { prepared.live_security = NULL; expected = -EINVAL; }
    if (!strcmp(name, "misaligned-blob")) { prepared.live_security = prepared_blob.bytes + 1; expected = -EINVAL; }
    if (!strcmp(name, "pointer-overflow")) { prepared.live_security = (void *)(UINTPTR_MAX - 3); expected = -EINVAL; }
    if (!strcmp(name, "extent-overflow")) { prepared.live_security = (void *)(UINTPTR_MAX - 63); expected = -EINVAL; }
    if (!strcmp(name, "resolver-error")) { resolver_error = -123; expected = -123; }
    if (!strcmp(name, "zero-sid")) { resolved_sid = 0; expected = -EINVAL; }
    if (!strcmp(name, "max-domain")) {
        char domain[64]; memset(domain, 'x', 63); domain[63] = 0; resolver_max_domain = true;
        CHECK(msu_credential_domain_prepare(target, domain, 63) == 0);
    } else CHECK(msu_credential_domain_prepare(target, "u:r:ksu:s0", 10) == expected);
    if (expected) {
        CHECK(unchanged());
        CHECK(resolver_calls == ((!strcmp(name, "resolver-error") || !strcmp(name, "zero-sid")) ? 1 : 0));
        return 0;
    }
    CHECK(resolver_calls == 1 && get_live(0) == 31 && get_live(1) == resolved_sid && get_live(2) == 51);
    CHECK(get_live(3) == 0 && get_live(4) == 0 && get_live(5) == 0);
    memcpy(before[0] + live_lbs + live_offsets[1], &resolved_sid, 4);
    memset(before[0] + live_lbs + live_offsets[3], 0, 4);
    memset(before[0] + live_lbs + live_offsets[4], 0, 4);
    memset(before[0] + live_lbs + live_offsets[5], 0, 4);
    CHECK(unchanged());
    return 0;
#endif
}
