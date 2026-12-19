"""Execute production authority selection and modern store iteration with protected-I/O fixtures."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[5]
parser = argparse.ArgumentParser()
parser.add_argument('--source', type=Path, default=ROOT / 'runtime/ultra/identity/kernel/su_durable_modern.c')
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--cc', help='Execute with this host C compiler instead of the default pinned Docker image.')
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=False)
source_bytes = args.source.read_bytes()
source = source_bytes.decode('utf-8-sig')
selection = source[source.index('#define MSU_AUTH_ROOT '):source.index('static int msu_auth_take(')]
unchanged = source[source.index('static noinline int msu_auth_catalog_unchanged('):source.index('static int msu_auth_one_store_once(')]
stores = source[source.index('static int msu_auth_one_store_once('):source.index('static int msu_auth_modern_read(')]
iteration = source[source.index('static int msu_auth_modern_read('):]
fixture = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#define GFP_KERNEL 0
#define noinline __attribute__((noinline))
#define MSU_SU_REGISTRY_MAX_UIDS 10000U
#define KERNEL_VERSION(a,b,c) (((a) << 16) | ((b) << 8) | (c))
#define LINUX_VERSION_CODE KERNEL_VERSION(6,6,0)
#define container_of(ptr,type,member) ((type *)((char *)(ptr) - offsetof(type,member)))
#define __kuid_val(uid) (uid)
#define uid_eq(a,b) ((a) == (b))
#define gid_eq(a,b) ((a) == (b))
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
struct timespec64 { int64_t tv_sec, tv_nsec; };
struct file { unsigned slot, refs; };
struct kstat { unsigned uid, gid, mode, nlink; u64 ino, dev, size; struct timespec64 mtime, ctime; };
struct dir_context { bool (*actor)(struct dir_context *,const char *,int,loff_t,u64,unsigned); };
struct node { char path[128]; const char *text; struct file file; struct kstat stat; };
static struct node nodes[16];
static unsigned node_count;
static int listed_current, listed_old, owner_queries;
static int scan_error, document_error;
static bool cross_user_denial, change_during_scan, change_catalog_during_scan;
static unsigned allocation_calls, allocation_fail_at, live_allocations;
static void *fixture_allocate(size_t count,size_t size)
{
    ++allocation_calls;
    if (allocation_calls == allocation_fail_at) return NULL;
    void *memory = calloc(count,size);
    if (memory) ++live_allocations;
    return memory;
}
static void fixture_free(void *memory)
{ if (memory) { assert(live_allocations); --live_allocations; free(memory); } }
static bool timespec64_equal(const struct timespec64 *a,const struct timespec64 *b)
{ return a->tv_sec == b->tv_sec && a->tv_nsec == b->tv_nsec; }
static struct file *msu_dynamic_file_inode(struct file *file) { return file; }
static void fput(struct file *file) { assert(file && file->refs); --file->refs; }
static void *kvmalloc_array(size_t count,size_t size,int flags) { (void)flags; return fixture_allocate(count,size); }
static void *kcalloc(size_t count,size_t size,int flags) { (void)flags; return fixture_allocate(count,size); }
static void *kzalloc(size_t size,int flags) { (void)flags; return fixture_allocate(1,size); }
static void kvfree(void *memory) { fixture_free(memory); }
static void kfree(void *memory) { fixture_free(memory); }
static long strscpy(char *to,const char *from,size_t capacity)
{ size_t length = strlen(from); if (length >= capacity) return -E2BIG; memcpy(to,from,length + 1); return (long)length; }
static void sort(void *base,size_t count,size_t size,int (*compare)(const void *,const void *),void *swap)
{ (void)swap; qsort(base,count,size,compare); }
static struct node *find_node(const char *path)
{ for (unsigned i = 0; i < node_count; ++i) if (!strcmp(nodes[i].path,path)) return &nodes[i]; return NULL; }
static struct node *add_node(const char *path,unsigned mode,const char *text)
{
    assert(node_count < 16);
    struct node *node = &nodes[node_count];
    snprintf(node->path,sizeof(node->path),"%s",path);
    node->file.slot = node_count++; node->text = text;
    node->stat.mode = mode; node->stat.nlink = 1;
    node->stat.dev = 1; node->stat.ino = node_count;
    node->stat.size = text ? strlen(text) : 0;
    return node;
}
static int msu_kernel_stat_protected_path(const char *path,bool directory,struct file **file,struct kstat *stat)
{
    struct node *node = find_node(path);
    if (!node) return -ENOENT;
    if (directory && !S_ISDIR(node->stat.mode)) return -ENOTDIR;
    *file = &node->file; ++node->file.refs; *stat = node->stat; return 0;
}
static int msu_kernel_read_protected_document(const char *path,size_t limit,struct file **file,
    void **bytes,size_t *size,struct kstat *stat)
{
    struct node *node = find_node(path);
    if (document_error && strstr(path,"/authorizations.bin")) return document_error;
    if (!node) return -ENOENT;
    if (!S_ISREG(node->stat.mode)) return -EINVAL;
    if (node->stat.size > limit) return -E2BIG;
    *bytes = fixture_allocate(1,node->stat.size ? node->stat.size : 1);
    if (!*bytes) return -ENOMEM;
    memcpy(*bytes,node->text,node->stat.size); *size = node->stat.size;
    *file = &node->file; ++node->file.refs; *stat = node->stat; return 0;
}
static int msu_kernel_iterate_protected_directory(const char *path,struct dir_context *context)
{
    size_t prefix = strlen(path);
    for (unsigned i = 0; i < node_count; ++i) {
        if (strncmp(nodes[i].path,path,prefix) || nodes[i].path[prefix] != '/') continue;
        const char *name = nodes[i].path + prefix + 1;
        if (strchr(name,'/')) continue;
        if (!context->actor(context,name,(int)strlen(name),0,nodes[i].stat.ino,0)) break;
    }
    return 0;
}
@SELECTION@
@UNCHANGED@
struct msu_su_verified_install { u32 full_uid; const void *pin,*members; u32 member_count; u8 installation_id[32]; };
struct msu_su_saved_grant { u32 full_uid, decision; u8 installation_id[32]; };
static int msu_auth_binary_open(const struct msu_auth_document *document,struct msu_auth_binary *binary)
{ (void)document; memset(binary,0,sizeof(*binary)); return 0; }
static int msu_auth_journal_read(const struct msu_auth_document *journal,
    const struct msu_auth_document *binary,u32 wanted,struct msu_auth_journal *state)
{ (void)journal; (void)binary; (void)wanted; memset(state,0,sizeof(*state)); return 0; }
static int msu_auth_binary_scan(const struct msu_auth_document *binary,
    const struct msu_auth_document *journal,u32 wanted,
    const struct msu_su_verified_install *installation,u32 *uids,u32 capacity,u32 *count,
    struct msu_su_saved_grant *grant)
{
    u32 manager = (u32)strtoul(binary->path + strlen(MSU_AUTH_ROOT) + 1,NULL,10);
    int error = 0;
    (void)installation; (void)journal;
    if (uids) {
        if (manager == 10481) ++listed_old; else ++listed_current;
        if (cross_user_denial && manager / 100000U == 1) *count = 0;
        else if (!capacity) error = -ENOSPC;
        else { uids[0] = 11001; *count = 1; }
    } else {
        ++owner_queries;
        if (wanted != 11001) error = -ENOENT;
        else { grant->full_uid = wanted; grant->decision = !(cross_user_denial && manager / 100000U == 1); }
    }
    if (change_during_scan) ++find_node(binary->path)->stat.ino;
    if (change_catalog_during_scan) ++nodes[0].stat.ino;
    return scan_error ? scan_error : error;
}
@STORES@
@ITERATION@
static bool released(void)
{
    if (live_allocations) return false;
    for (unsigned i = 0; i < node_count; ++i) if (nodes[i].file.refs) return false;
    return true;
}
static void reset(void)
{
    for (unsigned i = 0; i < node_count; ++i) assert(!nodes[i].file.refs);
    assert(!live_allocations);
    memset(nodes,0,sizeof(nodes)); node_count = 0;
    listed_current = listed_old = owner_queries = scan_error = document_error = 0;
    cross_user_denial = change_during_scan = change_catalog_during_scan = false;
    allocation_calls = allocation_fail_at = 0;
    add_node(MSU_AUTH_ROOT,S_IFDIR | 0700,NULL);
}
static struct node *add_manager(u32 uid)
{
    char path[128]; snprintf(path,sizeof(path),MSU_AUTH_ROOT "/%u",uid);
    struct node *directory = add_node(path,S_IFDIR | 0700,NULL);
    snprintf(path,sizeof(path),MSU_AUTH_ROOT "/%u/authorizations.bin",uid); add_node(path,S_IFREG | 0600,"binary boundary");
    snprintf(path,sizeof(path),MSU_AUTH_ROOT "/%u/superuser-journal.json",uid); add_node(path,S_IFREG | 0600,"journal boundary");
    return directory;
}
static struct node *add_locator(u32 user,const char *text)
{ char path[128]; snprintf(path,sizeof(path),MSU_AUTH_ROOT "/user-%u.authority",user); return add_node(path,S_IFREG | 0600,text); }
static int selected(u32 user,u32 *uid)
{
    struct msu_auth_catalog catalog;
    struct msu_auth_document locator = {0}, directory = {0};
    int error = msu_auth_catalog_read(&catalog);
    if (!error) {
        error = msu_auth_selected(&catalog,user,uid,&locator,&directory);
        msu_auth_drop(&locator); msu_auth_drop(&directory); msu_auth_catalog_drop(&catalog);
    }
    return error;
}
static int passed,failed;
static void expect(const char *name,int actual,int expected,bool detail)
{
    if (actual == expected && detail) { ++passed; printf("PASS %s\n",name); }
    else { ++failed; printf("FAIL %s: actual=%d expected=%d detail=%d\n",name,actual,expected,detail); }
}
static void coexist(void)
{
    reset(); add_manager(10481); add_manager(10498);
    add_locator(0,"MapleSU authorization locator v1\n0\n10498\n");
}
int main(void)
{
    u32 uid = 0, count = 0, uids[4] = {0}; int error;
    struct msu_su_verified_install install = {.full_uid=11001,.pin=&uid,.members=&uid,.member_count=1};
    struct msu_su_saved_grant grant = {0},original;
    coexist(); error = selected(0,&uid);
    expect("live-old-new-directory-valid-selector",error,0,uid == 10498);
    reset(); add_manager(10481); error = selected(0,&uid);
    expect("legacy-single-directory-without-selector",error,0,uid == 10481);
    reset(); add_manager(10481); add_manager(10498); error = selected(0,&uid);
    expect("multiple-directories-without-selector",error,-EUCLEAN,true);
    reset(); add_manager(10498); add_locator(0,"broken locator\n"); error = selected(0,&uid);
    expect("malformed-selector",error,-ESTALE,true);
    reset(); add_manager(10498); add_manager(110498);
    add_locator(0,"MapleSU authorization locator v1\n0\n110498\n"); error = selected(0,&uid);
    expect("selector-points-to-another-user",error,-ESTALE,true);
    reset(); add_manager(10498);
    add_locator(0,"MapleSU authorization locator v1\n1\n10498\n"); error = selected(0,&uid);
    expect("selector-contains-another-user",error,-ESTALE,true);
    reset(); add_manager(10498);
    add_locator(0,"MapleSU authorization locator v1\n0\n10499\n"); error = selected(0,&uid);
    expect("selector-points-to-missing-directory",error,-ESTALE,true);
    coexist(); nodes[0].stat.mode = S_IFDIR | 0777; error = selected(0,&uid);
    expect("root-directory-permission-error",error,-EPERM,true);
    coexist(); find_node(MSU_AUTH_ROOT "/user-0.authority")->stat.mode = S_IFREG | 0644;
    error = selected(0,&uid); expect("selector-permission-error",error,-EPERM,true);
    coexist(); find_node(MSU_AUTH_ROOT "/10498")->stat.mode = S_IFDIR | 0777;
    error = selected(0,&uid); expect("selected-directory-permission-error",error,-EPERM,true);
    coexist(); find_node(MSU_AUTH_ROOT "/10498")->stat.uid = 1000;
    error = selected(0,&uid); expect("selected-directory-owner-error",error,-EPERM,true);
    coexist(); error = msu_auth_modern_read(NULL,uids,4,&count,NULL);
    expect("modern-list-consumes-selected-store-once",error,0,
        count == 1 && uids[0] == 11001 && listed_current == 1 && !listed_old && owner_queries == 1);
    coexist(); error = msu_auth_modern_read(&install,NULL,0,NULL,&grant);
    expect("modern-grant-consumes-selected-store-once",error,0,
        grant.full_uid == 11001 && grant.decision == 1 && owner_queries == 1);
    reset(); add_manager(10498); add_manager(110498);
    add_locator(0,"MapleSU authorization locator v1\n0\n10498\n");
    add_locator(1,"MapleSU authorization locator v1\n1\n110498\n");
    error = msu_auth_modern_read(NULL,uids,4,&count,NULL);
    expect("different-user-duplicate-grant-stays-rejected",error,-EUCLEAN,true);
    reset(); add_manager(10498); add_manager(110498);
    add_locator(0,"MapleSU authorization locator v1\n0\n10498\n");
    add_locator(1,"MapleSU authorization locator v1\n1\n110498\n"); cross_user_denial = true;
    error = msu_auth_modern_read(NULL,uids,4,&count,NULL);
    expect("different-user-explicit-denial-stays-authoritative",error,-EUCLEAN,true);
    coexist(); error = msu_su_modern_authority_grant(&install,&grant);
    unsigned grant_allocations = allocation_calls;
    expect("public-grant-publishes-after-complete-revalidation",error,0,
        grant.full_uid == 11001 && grant.decision == 1 && grant_allocations > 2 && released());
    for (unsigned site = 1; site <= grant_allocations; ++site) {
        coexist(); memset(&grant,0xa5,sizeof(grant)); original = grant; allocation_fail_at = site;
        error = msu_su_modern_authority_grant(&install,&grant);
        char name[80]; snprintf(name,sizeof(name),"grant-allocation-%u-fails-without-output-or-leak",site);
        expect(name,error,-ENOMEM,!memcmp(&grant,&original,sizeof(grant)) && released());
    }
    coexist(); error = msu_su_modern_authority_list(uids,4,&count);
    unsigned list_allocations = allocation_calls;
    expect("public-list-publishes-after-complete-revalidation",error,0,
        count == 1 && uids[0] == 11001 && list_allocations > grant_allocations && released());
    for (unsigned site = 1; site <= list_allocations; ++site) {
        coexist(); memset(uids,0xa5,sizeof(uids)); u32 original_uids[4]; memcpy(original_uids,uids,sizeof(uids));
        count = 0x5a5a5a5a; allocation_fail_at = site;
        error = msu_su_modern_authority_list(uids,4,&count);
        char name[80]; snprintf(name,sizeof(name),"list-allocation-%u-fails-without-output-or-leak",site);
        expect(name,error,-ENOMEM,count == 0x5a5a5a5a && !memcmp(uids,original_uids,sizeof(uids)) && released());
    }
    for (unsigned site = 1; site <= 2; ++site) {
        coexist(); struct msu_auth_catalog catalog;
        assert(!msu_auth_catalog_read(&catalog));
        memset(&grant,0xa5,sizeof(grant)); original = grant; allocation_calls = 0; allocation_fail_at = site;
        error = msu_auth_one_store_once(&catalog,10498,install.full_uid,&install,NULL,0,NULL,&grant);
        allocation_fail_at = 0; msu_auth_catalog_drop(&catalog);
        expect(site == 1 ? "store-documents-allocation-failure" : "store-selected-allocation-failure",
            error,-ENOMEM,!memcmp(&grant,&original,sizeof(grant)) && released());
    }
    coexist(); memset(&grant,0xa5,sizeof(grant)); original = grant; scan_error = -EBADMSG;
    error = msu_su_modern_authority_grant(&install,&grant);
    expect("malformed-store-keeps-output-and-releases-scratch",error,-EBADMSG,
        owner_queries == 1 && !memcmp(&grant,&original,sizeof(grant)) && released());
    coexist(); memset(&grant,0xa5,sizeof(grant)); original = grant; document_error = -EINTR;
    error = msu_su_modern_authority_grant(&install,&grant);
    expect("interrupted-store-read-keeps-original-error-output-and-references",error,-EINTR,
        !owner_queries && !memcmp(&grant,&original,sizeof(grant)) && released());
    coexist(); memset(&grant,0xa5,sizeof(grant)); original = grant; scan_error = -EINTR;
    error = msu_su_modern_authority_grant(&install,&grant);
    expect("interrupted-grant-scan-does-not-retry-or-publish",error,-EINTR,
        owner_queries == 1 && !memcmp(&grant,&original,sizeof(grant)) && released());
    coexist(); memset(uids,0xa5,sizeof(uids)); u32 interrupted_uids[4]; memcpy(interrupted_uids,uids,sizeof(uids));
    count = 0x5a5a5a5a; scan_error = -EINTR;
    error = msu_su_modern_authority_list(uids,4,&count);
    expect("interrupted-list-scan-does-not-retry-or-publish",error,-EINTR,
        listed_current == 1 && !owner_queries && count == 0x5a5a5a5a && !memcmp(uids,interrupted_uids,sizeof(uids)) && released());
    coexist(); memset(&grant,0xa5,sizeof(grant)); original = grant; scan_error = -EBADMSG; change_during_scan = true;
    error = msu_su_modern_authority_grant(&install,&grant);
    expect("changing-store-keeps-eagain-and-bounded-retry",error,-EAGAIN,
        owner_queries == 3 && !memcmp(&grant,&original,sizeof(grant)) && released());
    coexist(); memset(&grant,0xa5,sizeof(grant)); original = grant; change_catalog_during_scan = true;
    error = msu_su_modern_authority_grant(&install,&grant);
    expect("catalog-changed-after-grant-keeps-output-unpublished",error,-EAGAIN,
        owner_queries == 1 && !memcmp(&grant,&original,sizeof(grant)) && released());
    coexist(); memset(&grant,0xa5,sizeof(grant)); original = grant; install.full_uid = 11002;
    error = msu_su_modern_authority_grant(&install,&grant);
    expect("no-grant-keeps-output-unpublished",error,-ENOENT,
        !memcmp(&grant,&original,sizeof(grant)) && released());
    coexist(); memset(&grant,0xa5,sizeof(grant)); original = grant; nodes[0].stat.mode = S_IFDIR | 0777;
    error = msu_su_modern_authority_grant(&install,&grant);
    expect("catalog-permission-failure-releases-allocation",error,-EPERM,
        !memcmp(&grant,&original,sizeof(grant)) && released());
    reset(); node_count = 0; memset(&grant,0xa5,sizeof(grant)); original = grant;
    error = msu_su_modern_authority_grant(&install,&grant);
    expect("missing-catalog-keeps-enodata-and-output",error,-ENODATA,
        !memcmp(&grant,&original,sizeof(grant)) && released());
    reset(); printf("RESULT passed=%d failed=%d total=%d\n",passed,failed,passed + failed);
    return failed ? 1 : 0;
}
'''.replace('@SELECTION@', selection).replace('@UNCHANGED@', unchanged).replace('@STORES@', stores).replace('@ITERATION@', iteration)
(args.output / 'fixture.c').write_text(fixture, encoding='utf-8')
compile_exit = test_exit = None
run_command = None
if args.cc:
    executable = args.output / ('fixture.exe' if os.name == 'nt' else 'fixture')
    command = [args.cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-Wno-sign-compare',
               str(args.output / 'fixture.c'), '-o', str(executable)]
    compiled = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45)
    (args.output / 'compile.log').write_text(compiled.stdout + compiled.stderr, encoding='utf-8')
    compile_exit = exit_code = compiled.returncode
    stdout, stderr = compiled.stdout, compiled.stderr
    if compile_exit == 0:
        run_command = [str(executable.resolve())]
        tested = subprocess.run(run_command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15)
        (args.output / 'test.log').write_text(tested.stdout + tested.stderr, encoding='utf-8')
        test_exit = exit_code = tested.returncode
        stdout += tested.stdout
        stderr += tested.stderr
else:
    container_user = ['--user', f'{os.getuid()}:{os.getgid()}'] if os.name == 'posix' else []
    command = ['docker', 'run', '--rm', '--pull', 'never', '--network', 'none', '--cap-drop', 'ALL', *container_user,
        '--security-opt', 'no-new-privileges', '--mount', 'type=bind,source=' + args.output.resolve().as_posix() + ',target=/test',
        '--entrypoint', 'sh', 'sha256:51159bc935c75a282fc65bc87e02f16bd098d1cdf55dc558c4fdd0fcf7a132e2', '-ec',
        'cc -std=c11 -Wall -Wextra -Werror -Wno-unused-function -Wno-sign-compare /test/fixture.c -o /test/fixture && /test/fixture']
    result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace')
    exit_code, stdout, stderr = result.returncode, result.stdout, result.stderr
(args.output / 'stdout.log').write_text(stdout, encoding='utf-8')
(args.output / 'stderr.log').write_text(stderr, encoding='utf-8')
counts = re.search(r'RESULT passed=(\d+) failed=(\d+) total=(\d+)', stdout)
unchanged_input = args.source.read_bytes() == source_bytes
receipt = dict(source=args.source.resolve().as_posix(), sourceSha256=hashlib.sha256(source_bytes).hexdigest(),
    command=command, runCommand=run_command, compileExit=compile_exit, testExit=test_exit, exitCode=exit_code,
    executionMode='host' if args.cc else 'pinned-docker', actualSelectionAndIterationExtracted=True, actualStoreFunctionsExtracted=True,
    actualPublicAuthorityFunctionsExtracted=True, allocationFailuresInjected=True, productionInputUnchanged=unchanged_input,
    scenarios=dict(zip(('passed','failed','total'),map(int,counts.groups()))) if counts else None,
    protectedIoMocked=True, authorizationBinaryDecodeMocked=True, deviceAcceptanceQualified=False,
    passed=exit_code == 0 and unchanged_input and counts is not None and int(counts[2]) == 0 and int(counts[1]) == int(counts[3]))
(args.output / 'RESULT.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
print(stdout + stderr, end='')
raise SystemExit(0 if receipt['passed'] else exit_code or 1)
