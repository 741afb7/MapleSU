"""Compile real Ultra Profile and compatibility query functions on the host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[5]
SDK = 'runtime/maplesu-sdk/sdk/src/module/su_redirect_tu/kernel/'
IDENTITY = 'runtime/ultra/identity/kernel/'


def extract(text, signature):
    start = text.index(signature)
    opening = text.index('{', start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end] + (';' if signature.startswith(('struct ', 'enum ')) else '')


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--resolve-source', type=Path)
    parser.add_argument('--compat-source', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    resolve = args.resolve_source or args.root / SDK / 'su_profile_resolve.c'
    compat = args.compat_source or args.root / IDENTITY / 'manager_ksu_compat.c'
    sources = {name: path.read_text(encoding='utf-8-sig') for name, path in {
        'resolve': resolve, 'compat': compat,
        'registry': args.root / SDK / 'su_install_registry.h',
        'apply': args.root / SDK / 'su_profile_apply.c',
        'profile': args.root / IDENTITY / 'manager_credential_profile.h',
        'management': args.root / IDENTITY / 'manager_management.c',
        'domain': args.root / IDENTITY / 'manager_credential_domain.c',
        'compat_header': args.root / IDENTITY / 'manager_ksu_compat.h',
    }.items()}
    declarations = '\n'.join(line for key in ('registry', 'profile', 'compat_header')
        for line in sources[key].splitlines() if line.startswith('#define MSU_'))
    declarations += '\n' + '\n'.join(extract(sources[key], signature) for key, signature in (
        ('registry', 'struct msu_su_profile {'),
        ('registry', 'enum msu_su_non_root_umount_policy {'),
        ('profile', 'struct msu_credential_profile {'),
        ('compat_header', 'struct msu_ksu_compat_info {'),
        ('compat_header', 'struct msu_ksu_compat_uid {'),
        ('compat', 'struct msu_ksu_descriptor {')))
    functions = '\n'.join(extract(sources[key], signature) for key, signature in (
        ('resolve', 'int msu_su_profile_resolve_root('),
        ('apply', 'static int msu_su_profile_normalize('),
        ('management', 'int msu_credential_profile_validate('),
        ('domain', 'int msu_credential_domain_prepare('),
        ('compat', 'static int msu_ksu_root('),
        ('compat', 'static long msu_ksu_ioctl(')))
    # Windows LLP64 needs a pointer-sized ioctl argument; the function body is unchanged.
    functions = functions.replace('unsigned long argument', 'uintptr_t argument')
    fixture = r'''
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef ESTALE
#define ESTALE 116
#endif
#define CAP_LAST_CAP 40
#define CONFIG_MULTIUSER 1
#define MSU_MANAGEMENT_PROFILE_DOMAIN_VERIFIED 0
#define __user
#define MSU_DYN_FIELD(value, type, member) ((value)->member)
#define __kuid_val(value) (value)
#define CHECK(value) do { if (!(value)) { printf("FAIL line %d: %s\n", __LINE__, #value); return 1; } } while (0)
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef struct { u64 inheritable, permitted, effective, bounding, ambient; } maplesu_caps_v3;
@DECLARATIONS@
struct user_namespace { int id; };
struct cred { u32 uid, euid; struct user_namespace *user_ns; };
struct file { void *private_data; };
static struct user_namespace init_user_ns, child_ns;
static struct cred caller = {0, 0, &init_user_ns}, other;
static bool layout = true, task = true, atomic_context, irq_disabled, mismatch;
static int validates, fail_validate, query_error, query_calls, sid_calls, domain_calls;
static int input_error, output_error;
static u32 queried_uid, manager_appid = MSU_KSU_COMPAT_INVALID_APPID;
static bool registry_granted;
static enum msu_su_non_root_umount_policy registry_policy;
static bool msu_runtime_layout_ready(void) { return layout; }
static bool in_task(void) { return task; }
static bool in_atomic(void) { return atomic_context; }
static bool irqs_disabled(void) { return irq_disabled; }
static const struct cred *msu_dynamic_current_cred(void) { return &caller; }
static const struct cred *msu_dynamic_current_real_cred(void) { return mismatch ? &other : &caller; }
static u32 make_kuid(const void *ns, u32 uid) { (void)ns; return uid; }
static u32 make_kgid(const void *ns, u32 gid) { (void)ns; return gid; }
static bool uid_valid(u32 uid) { return uid != ~0U; }
static bool gid_valid(u32 gid) { return gid != ~0U; }
static int msu_task_profile_flags_supported(u64 flags) { return flags ? -EOPNOTSUPP : 0; }
static int msu_su_profile_namespace_supported(int mode) { return mode ? -EOPNOTSUPP : 0; }
static int msu_credential_domain_supported(void) { ++domain_calls; return -EOPNOTSUPP; }
static int security_secctx_to_secid(const char *domain, u32 length, u32 *sid)
{ (void)domain; (void)length; (void)sid; ++sid_calls; return -EINVAL; }
static void security_cred_getsecid(const struct cred *cred, u32 *sid) { (void)cred; *sid = 1; }
static int msu_su_runtime_ksu_validate(u64 fence)
{ ++validates; return fence != 7 || validates == fail_validate ? -ESTALE : 0; }
static int msu_manager_resident_ksu_appid(u32 *appid) { *appid = manager_appid; return 0; }
static int msu_su_runtime_ksu_query(u64 fence, u32 uid, bool *granted, enum msu_su_non_root_umount_policy *policy)
{ (void)fence; ++query_calls; queried_uid = uid; if (query_error) return query_error; *granted = registry_granted; *policy = registry_policy; return 0; }
static int copy_from_user(void *out, const void *in, size_t size) { if (input_error) return 1; memcpy(out, in, size); return 0; }
static int copy_to_user(void *out, const void *in, size_t size) { if (output_error) return 1; memcpy(out, in, size); return 0; }
@FUNCTIONS@
static int profile_checks(void)
{
    struct msu_su_profile saved = {.use_default = true}, effective, original, alias;
    struct msu_credential_profile normalized;
    strcpy(saved.selinux_domain, "u:r:custom:s0");
    CHECK(msu_su_profile_resolve_root(&saved, &effective) == 0);
    CHECK(effective.selinux_domain[0] == 0);
    CHECK(!effective.use_default && !effective.uid && !effective.gid);
    CHECK(effective.groups_count == 1 && effective.groups[0] == 0);
    CHECK(effective.effective == (1ULL << (CAP_LAST_CAP + 1)) - 1);
    CHECK(msu_su_profile_normalize(&effective, &normalized) == 0);
    CHECK(!normalized.selinux_domain[0]);
    CHECK(msu_credential_profile_validate(&normalized) == 0 && domain_calls == 0);
    CHECK(msu_credential_domain_prepare(&caller, "", 0) == 0);
    saved.use_default = false; saved.groups_count = 1; saved.groups[0] = 12;
    CHECK(msu_su_profile_resolve_root(&saved, &effective) == 0);
    CHECK(strcmp(effective.selinux_domain, "u:r:custom:s0") == 0 && effective.groups[0] == 12);
    CHECK(msu_su_profile_normalize(&effective, &normalized) == 0);
    CHECK(strcmp(normalized.selinux_domain, saved.selinux_domain) == 0);
    CHECK(msu_credential_profile_validate(&normalized) == -EOPNOTSUPP && domain_calls == 1);
    CHECK(msu_credential_domain_prepare(&caller, saved.selinux_domain, strlen(saved.selinux_domain)) == -EOPNOTSUPP);
    alias = saved; original = saved;
    CHECK(msu_su_profile_resolve_root(&alias, &alias) == 0);
    CHECK(!memcmp(&alias, &effective, sizeof(alias)));
    CHECK(!memcmp(&saved, &original, sizeof(saved)));
    alias = saved; alias.use_default = true;
    CHECK(msu_su_profile_resolve_root(&alias, &effective) == 0);
    CHECK(msu_su_profile_resolve_root(&alias, &alias) == 0);
    CHECK(!memcmp(&alias, &effective, sizeof(alias)));
    memset(&effective, 0xa5, sizeof(effective)); original = effective;
    CHECK(msu_su_profile_resolve_root(NULL, &effective) == -EINVAL);
    CHECK(!memcmp(&effective, &original, sizeof(effective)));
    CHECK(msu_su_profile_resolve_root(&saved, NULL) == -EINVAL);
    saved.non_root = true; CHECK(msu_su_profile_resolve_root(&saved, &effective) == -EOPNOTSUPP);
    CHECK(!memcmp(&effective, &original, sizeof(effective)));
    saved.non_root = false; memset(saved.template_name, 'x', sizeof(saved.template_name));
    CHECK(msu_su_profile_resolve_root(&saved, &effective) == -EINVAL);
    CHECK(!memcmp(&effective, &original, sizeof(effective)));
    alias = saved; original = alias;
    CHECK(msu_su_profile_resolve_root(&alias, &alias) == -EINVAL);
    CHECK(!memcmp(&alias, &original, sizeof(alias)));
    puts("PASS default empty-domain, normalize/validate, custom-domain errors and invalid Profile inputs");
    return 0;
}
static int ioctl_checks(void)
{
    struct msu_ksu_descriptor descriptor = {7}; struct file file = {&descriptor};
    struct msu_ksu_compat_uid uid = {0}; long result;
#define QUERY(command) (validates = 0, msu_ksu_ioctl(&file, command, (uintptr_t)&uid))
    registry_granted = false;
    CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == 0 && uid.value == 0 && validates == 2 && !sid_calls);
    registry_granted = true;
    CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == 0 && uid.value == 1 && !sid_calls);
    uid.uid = 210234; registry_granted = false;
    CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == 0 && uid.value == 0 && queried_uid == 210234);
    registry_granted = true;
    CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == 0 && uid.value == 1);
    registry_policy = MSU_SU_NON_ROOT_UMOUNT_ENABLED;
    CHECK(QUERY(MSU_KSU_COMPAT_UID_SHOULD_UMOUNT) == 0 && uid.value == 1);
    manager_appid = 10234; registry_granted = false;
    CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == 0 && uid.value == 1);
    CHECK(QUERY(MSU_KSU_COMPAT_UID_SHOULD_UMOUNT) == 0 && uid.value == 0);
    manager_appid = MSU_KSU_COMPAT_INVALID_APPID;
    uid.value = 99; query_error = -EINPROGRESS;
    CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EINPROGRESS && uid.value == 99);
    query_error = 0; fail_validate = 1;
    CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -ESTALE && uid.value == 99);
    fail_validate = 2;
    CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -ESTALE && uid.value == 99);
    fail_validate = 0;
    caller.uid = 1000; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EPERM); caller.uid = 0;
    caller.euid = 1000; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EPERM); caller.euid = 0;
    caller.user_ns = &child_ns; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EPERM); caller.user_ns = &init_user_ns;
    mismatch = true; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EPERM); mismatch = false;
    layout = false; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EAGAIN); layout = true;
    task = false; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EWOULDBLOCK); task = true;
    atomic_context = true; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EWOULDBLOCK); atomic_context = false;
    irq_disabled = true; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EWOULDBLOCK); irq_disabled = false;
    input_error = 1; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EFAULT); input_error = 0;
    output_error = 1; CHECK(QUERY(MSU_KSU_COMPAT_UID_GRANTED_ROOT) == -EFAULT); output_error = 0;
    result = QUERY(0); CHECK(result == -ENOTTY);
    CHECK(!sid_calls);
    puts("PASS UID0/fullUID registry results, Manager policy, root caller, two fences and native query/copy errors");
    return 0;
}
int main(int argc, char **argv) { return argc == 2 && !strcmp(argv[1], "profile") ? profile_checks() : ioctl_checks(); }
'''.replace('@DECLARATIONS@', declarations).replace('@FUNCTIONS@', functions)
    path = args.output / 'fixture.c'
    path.write_text(fixture, encoding='utf-8')
    binary = args.output / 'fixture.exe'
    command = [os.environ.get('BRIDGE_FIXTURE_CC', 'C:/msys64/ucrt64/bin/gcc.exe'),
        '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
        str(path), '-o', str(binary)]
    compilation = subprocess.run(command, capture_output=True, text=True, timeout=25)
    results = {'compile': {'exitCode': compilation.returncode, 'stdout': compilation.stdout, 'stderr': compilation.stderr}}
    if not compilation.returncode:
        for mode in ('profile', 'ioctl'):
            result = subprocess.run([str(binary), mode], capture_output=True, text=True, timeout=5)
            results[mode] = {'exitCode': result.returncode, 'stdout': result.stdout, 'stderr': result.stderr}
    receipt = {'results': results, 'actualProductionFunctionsExtracted': True,
        'resolveSha256': hashlib.sha256(resolve.read_bytes()).hexdigest(),
        'compatSha256': hashlib.sha256(compat.read_bytes()).hexdigest(),
        'deviceAcceptanceQualified': False}
    (args.output / 'RESULT.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, indent=2))
    return any(result['exitCode'] for result in results.values())


if __name__ == '__main__':
    raise SystemExit(run())
