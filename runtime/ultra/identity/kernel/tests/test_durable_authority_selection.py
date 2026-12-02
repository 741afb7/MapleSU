"""Execute production authority selection and modern store iteration with protected-I/O fixtures."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[5]
parser = argparse.ArgumentParser()
parser.add_argument('--source', type=Path, default=ROOT / 'runtime/ultra/identity/kernel/su_durable_modern.c')
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=False)
source = args.source.read_text(encoding='utf-8-sig')
selection = source[source.index('#define MSU_AUTH_ROOT '):source.index('static int msu_auth_take(')]
unchanged = source[source.index('static int msu_auth_catalog_unchanged('):source.index('static int msu_auth_one_store(')]
iteration = source[source.index('static int msu_auth_modern_read('):source.index('int msu_su_modern_authority_list(')]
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
static bool cross_user_denial;
static bool timespec64_equal(const struct timespec64 *a,const struct timespec64 *b)
{ return a->tv_sec == b->tv_sec && a->tv_nsec == b->tv_nsec; }
static struct file *file_inode(struct file *file) { return file; }
static void fput(struct file *file) { assert(file && file->refs); --file->refs; }
static void *kvmalloc_array(size_t count,size_t size,int flags) { (void)flags; return calloc(count,size); }
static void *kcalloc(size_t count,size_t size,int flags) { (void)flags; return calloc(count,size); }
static void kvfree(void *memory) { free(memory); }
static void kfree(void *memory) { free(memory); }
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
    if (!node) return -ENOENT;
    if (!S_ISREG(node->stat.mode)) return -EINVAL;
    if (node->stat.size > limit) return -E2BIG;
    *bytes = malloc(node->stat.size ? node->stat.size : 1);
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
struct msu_su_verified_install { u32 full_uid; };
struct msu_su_saved_grant { u32 full_uid, decision; };
static int msu_auth_one_store(struct msu_auth_catalog *catalog,u32 manager,u32 wanted,
    const struct msu_su_verified_install *installation,u32 *uids,u32 capacity,u32 *count,
    struct msu_su_saved_grant *grant)
{
    struct msu_auth_document locator = {0}, directory = {0};
    (void)installation;
    int error = msu_auth_selected(catalog,manager / 100000U,&manager,&locator,&directory);
    if (!error && uids) {
        if (manager == 10481) ++listed_old; else ++listed_current;
        if (cross_user_denial && manager / 100000U == 1) *count = 0;
        else if (!capacity) error = -ENOSPC;
        else { uids[0] = 11001; *count = 1; }
    } else if (!error) {
        ++owner_queries;
        if (wanted != 11001) error = -ENOENT;
        else { grant->full_uid = wanted; grant->decision = !(cross_user_denial && manager / 100000U == 1); }
    }
    msu_auth_drop(&locator); msu_auth_drop(&directory);
    return error;
}
@ITERATION@
static void reset(void)
{
    for (unsigned i = 0; i < node_count; ++i) assert(!nodes[i].file.refs);
    memset(nodes,0,sizeof(nodes)); node_count = 0;
    listed_current = listed_old = owner_queries = 0; cross_user_denial = false;
    add_node(MSU_AUTH_ROOT,S_IFDIR | 0700,NULL);
}
static struct node *add_manager(u32 uid)
{ char path[128]; snprintf(path,sizeof(path),MSU_AUTH_ROOT "/%u",uid); return add_node(path,S_IFDIR | 0700,NULL); }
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
    struct msu_su_verified_install install = {11001}; struct msu_su_saved_grant grant = {0};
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
    reset(); printf("RESULT passed=%d failed=%d total=%d\n",passed,failed,passed + failed);
    return failed ? 1 : 0;
}
'''.replace('@SELECTION@', selection).replace('@UNCHANGED@', unchanged).replace('@ITERATION@', iteration)
(args.output / 'fixture.c').write_text(fixture, encoding='utf-8')
command = ['docker', 'run', '--rm', '--pull', 'never', '--network', 'none', '--cap-drop', 'ALL',
    '--security-opt', 'no-new-privileges', '--mount', 'type=bind,source=' + args.output.resolve().as_posix() + ',target=/test',
    '--entrypoint', 'sh', 'sha256:51159bc935c75a282fc65bc87e02f16bd098d1cdf55dc558c4fdd0fcf7a132e2', '-ec',
    'cc -std=c11 -Wall -Wextra -Werror -Wno-unused-function -Wno-sign-compare /test/fixture.c -o /test/fixture && /test/fixture']
result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace')
(args.output / 'stdout.log').write_text(result.stdout, encoding='utf-8')
(args.output / 'stderr.log').write_text(result.stderr, encoding='utf-8')
receipt = dict(source=args.source.resolve().as_posix(), sourceSha256=hashlib.sha256(args.source.read_bytes()).hexdigest(),
    command=command, exitCode=result.returncode, actualSelectionAndIterationExtracted=True, expectedScenarios=15,
    protectedIoMocked=True, authorizationBinaryDecodeMocked=True, deviceAcceptanceQualified=False,
    passed=result.returncode == 0 and 'RESULT passed=15 failed=0 total=15' in result.stdout)
(args.output / 'RESULT.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
print(result.stdout + result.stderr, end='')
raise SystemExit(result.returncode)
