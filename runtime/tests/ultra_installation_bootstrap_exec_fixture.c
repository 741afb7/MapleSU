/* Host seams for exact production installation and bootstrap exec functions. */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include "request_protocol.h"
/* Match the native ARM64 LP64 ABI without editing extracted production bodies. */
#if defined(_WIN32) && defined(__GNUC__)
#define long __INT64_TYPE__
#endif
#undef assert
#define assert(condition) do { if(!(condition)) { fprintf(stderr,"assertion failed: %s (%s:%d)\n",#condition,__FILE__,__LINE__); exit(97); } } while(0)
#undef EOPNOTSUPP
#define EOPNOTSUPP 95
#undef ENODATA
#define ENODATA 61
#undef ETXTBSY
#define ETXTBSY 26
#undef EINPROGRESS
#define EINPROGRESS 115
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef unsigned int umode_t;
#ifndef ESTALE
#define ESTALE 116
#endif
#ifndef ESHUTDOWN
#define ESHUTDOWN 108
#endif
#ifndef EBADMSG
#define EBADMSG 74
#endif
#ifndef EOPNOTSUPP
#define EOPNOTSUPP 95
#endif
#ifndef O_CLOEXEC
#define O_CLOEXEC 02000000
#endif
#ifndef SIGKILL
#define SIGKILL 9
#endif
#define MSU_BOOT_SDK_NATIVE 1
#define __user
#define GFP_KERNEL 0
#define STATX_BASIC_STATS 0
#define AT_STATX_SYNC_AS_STAT 0
#define GLOBAL_ROOT_UID 0U
#define LINUX_VERSION_CODE 0x060600
#define KERNEL_VERSION(a,b,c) (((a)<<16)|((b)<<8)|(c))
#define MSU_DYN_FIELD(object,type,member) ((object)->member)
#define DEFINE_MUTEX(name) int name
#define READ_ONCE(value) (value)
#define WRITE_ONCE(target,value) ((target)=(value))
#define rcu_access_pointer(value) (value)
#define rcu_dereference_protected(value,condition) (value)
#define rcu_dereference_raw(value) (value)
#define rcu_assign_pointer(target,value) ((target)=(value))
#define BITS_PER_LONG (sizeof(unsigned long)*8)
#define array_index_nospec(index,size) (index)
static void __clear_bit(unsigned bit,unsigned long *value) { *value &= ~(1UL<<bit); }
#define __kuid_val(value) (value)
#define uid_eq(a,b) ((a)==(b))
#define untagged_addr(value) (value)
#define ALIGN(value,alignment) (((value)+(alignment)-1)&~((alignment)-1))
#define IS_ERR(value) ((uintptr_t)(value)>=(uintptr_t)-4095)
#define ERR_PTR(error) ((void *)(intptr_t)(error))
#define PTR_ERR(value) ((long)(intptr_t)(value))
#define IS_ERR_OR_NULL(value) (!(value)||IS_ERR(value))
#define pr_err(...) ((void)0)
#define pr_info(...) ((void)0)
#define pr_warn(...) ((void)0)
struct user_namespace { int id; };
struct group_info { int id; };
struct inode { unsigned i_uid,i_mode,i_nlink; u64 ino,dev; int denied; };
struct path { struct inode *inode; void *dentry,*mnt; };
struct file { struct inode *f_inode; struct path f_path; int refs; };
struct kstat { unsigned uid,mode,nlink; u64 ino,dev; };
struct cred { unsigned uid,euid; struct user_namespace *user_ns; struct group_info *group_info; int refs; };
struct mm_struct { int refs; struct file *exe; };
struct fdtable { unsigned max_fds; struct file **fd; unsigned long *open_fds,*full_fds_bits,*close_on_exec; };
struct files_struct { int count; int file_lock; struct fdtable *fdt; unsigned next_fd; };
struct task_struct { struct mm_struct *mm; const struct cred *cred,*real_cred; u64 self_exec_id; struct files_struct *files; int pid; unsigned flags; };
struct pt_regs { unsigned long regs[31],sp,pc,pstate; };
typedef int (*msu_installation_revoke_fn)(void *,const maplesu_host_instance *,const unsigned char [16],u32 *);
static struct user_namespace init_user_ns={0},foreign_ns={1};
static struct group_info ordinary_groups={0},private_groups={1};
static struct inode directory_inode={0,S_IFDIR|0700,1,100,1,0},helper_inode={0,S_IFREG|0700,1,101,1,0},other_inode={0,S_IFREG|0700,1,102,1,0};
static struct file directory_file={&directory_inode,{&directory_inode,(void*)1,(void*)2},1},helper_file={&helper_inode,{&helper_inode,(void*)3,(void*)2},1},other_file={&other_inode,{&other_inode,(void*)4,(void*)2},1};
static struct cred parent_cred={0,0,&init_user_ns,&ordinary_groups,4};
static struct cred prepared_pool[8],exec_pool[8];
static struct mm_struct old_mm={1,NULL},new_mm={1,NULL};
static struct file *fd_slots[16];
static unsigned long open_bits,full_bits,cloexec_bits;
static struct fdtable fd_table={16,fd_slots,&open_bits,&full_bits,&cloexec_bits};
static struct files_struct task_files={1,0,&fd_table,0};
static struct task_struct task={&old_mm,&parent_cred,&parent_cred,10,&task_files,42,0};
#define current (&task)
static struct file *fd_file;
static int installed_fd=-1,fd_cloexec;
static unsigned locks,opens,guards,prepares,aborts,commits,original_calls,signals,close_calls,free_calls;
static int allocation_failure,prepare_failure,root_prepare_failure,fd_failure,copy_failure,path_failure,record_failure,guard_failure,getattr_failure,deny_failure;
static int original_mode,change_generation,close_generation,post_bad_file,post_bad_group,post_bad_id,reuse_fd,deny_calls,lease_deny_failure,precommit_cancel;
static maplesu_installation_record_v3 disk_record;
static const char helper_name[]="/data/ABCDEFGHIJKLMNOP/init";
static unsigned char user_stack[1024];
static struct pt_regs original_regs;
static const struct cred *msu_dynamic_current_cred(void) { return current->cred; }
static const struct cred *msu_dynamic_current_real_cred(void) { return current->real_cred; }
static unsigned msu_dynamic_current_uid(void) { return current->cred->uid; }
static unsigned msu_dynamic_current_euid(void) { return current->cred->euid; }
static struct user_namespace *msu_dynamic_current_user_ns(void) { return current->cred->user_ns; }
static bool msu_runtime_layout_ready(void) { return true; }
static bool in_task(void) { return true; }
static bool in_atomic(void) { return false; }
static bool irqs_disabled(void) { return false; }
static void mutex_lock(int *lock) { (void)lock; assert(!locks++); }
static void mutex_unlock(int *lock) { (void)lock; assert(locks--==1); }
static void spin_lock(int *lock) { assert(!(*lock)++); }
static void spin_unlock(int *lock) { assert((*lock)--==1); }
static void *kzalloc(size_t bytes,int flags) { (void)flags; return allocation_failure?NULL:calloc(1,bytes); }
static void kfree(void *value) { if(value) ++free_calls; free(value); }
static struct inode *msu_dynamic_file_inode(const struct file *file) { return file->f_inode; }
static struct file *msu_dynamic_get_file(struct file *file) { assert(file&&file->refs>0); ++file->refs; return file; }
static void fput(struct file *file) { assert(file&&file->refs>0); --file->refs; }
static int deny_write_access(struct file *file) { ++deny_calls; if(deny_failure||(lease_deny_failure&&deny_calls==2)) return -ETXTBSY; ++file->f_inode->denied; return 0; }
static void allow_write_access(struct file *file) { assert(file&&file->f_inode->denied>0); --file->f_inode->denied; }
static u64 huge_encode_dev(u64 value) { return value; }
static int vfs_getattr(const struct path *path,struct kstat *stat,unsigned mask,unsigned flags) {
    (void)mask;(void)flags; if(getattr_failure) return -EACCES;
    *stat=(struct kstat){path->inode->i_uid,path->inode->i_mode,path->inode->i_nlink,path->inode->ino,path->inode->dev}; return 0;
}
static struct file *msu_kernel_open_installation_path(const char *path,bool directory) {
    ++opens; if(path_failure) return ERR_PTR(-EACCES);
    assert(!strcmp(path,directory?"/data/ABCDEFGHIJKLMNOP":helper_name));
    return msu_dynamic_get_file(directory?&directory_file:&helper_file);
}
static long msu_kernel_read_installation_record(struct file *directory,void *output,size_t bytes) {
    assert(directory==&directory_file&&bytes==sizeof(disk_record));
    if(record_failure) return -ENODATA; memcpy(output,&disk_record,bytes); return (long)bytes;
}
static int msu_kernel_installation_boot_id(char output[40]) { memset(output,0,40); memcpy(output,"11111111-1111-1111-1111-111111111111",36); return 0; }
static int msu_kernel_write_installation_guard(struct file *directory,const void *guard,size_t bytes) {
    (void)guard; assert(directory==&directory_file&&bytes==88); ++guards; return guard_failure?-EACCES:0;
}
static int msu_runtime_service_revoke(const maplesu_host_instance *host,u64 service,u32 *effects) { (void)host;(void)service;(void)effects; return 0; }
static int msu_early_fixed_provider_revoke(const maplesu_host_instance *host,const unsigned char generation[16],u32 *effects) { (void)host;(void)generation;(void)effects; return 0; }
static struct file *get_task_exe_file(struct task_struct *owner) { return owner->mm&&owner->mm->exe?msu_dynamic_get_file(owner->mm->exe):NULL; }
static bool path_equal(const struct path *a,const struct path *b) { return a->dentry==b->dentry&&a->mnt==b->mnt; }
static int atomic_read(const int *value) { return *value; }
static const struct cred *msu_dynamic_get_cred(const struct cred *cred) { assert(cred&&cred->refs>0); ++((struct cred*)cred)->refs; return cred; }
static const struct cred *msu_dynamic_get_current_cred(void) { return msu_dynamic_get_cred(current->cred); }
static void msu_dynamic_put_cred(const struct cred *cred) { if(cred) { assert(cred->refs>0); --((struct cred*)cred)->refs; } }
static void msu_dynamic_mmgrab(struct mm_struct *mm) { assert(mm->refs>0); ++mm->refs; }
static void msu_dynamic_mmdrop(struct mm_struct *mm) { assert(mm->refs>0); --mm->refs; }
static struct cred *prepare_creds(void) {
    ++prepares; if(prepare_failure) return NULL; assert(prepares<=8);
    struct cred *cred=&prepared_pool[prepares-1]; *cred=*current->cred; cred->refs=1; return cred;
}
static int msu_native_root_prepare(struct cred *cred);
static int commit_creds(struct cred *cred) {
    assert(current->cred==current->real_cred&&cred->refs>0); ++commits;
    ++cred->refs; msu_dynamic_put_cred(current->cred); msu_dynamic_put_cred(current->real_cred);
    current->cred=current->real_cred=cred; return 0;
}
static void abort_creds(struct cred *cred) { assert(cred!=current->cred); ++aborts; msu_dynamic_put_cred(cred); }
static long strncpy_from_user(char *output,const char *input,long bytes) {
    if(!input) return -EFAULT; size_t length=strlen(input); size_t count=length<(size_t)bytes?length+1:(size_t)bytes;
    memcpy(output,input,count); return length<(size_t)bytes?(long)length:bytes;
}
static unsigned long copy_to_user(void *output,const void *input,size_t bytes) { if(copy_failure) return bytes; memcpy(output,input,bytes); return 0; }
static int get_unused_fd_flags(unsigned flags) { if(fd_failure) return -EMFILE; assert(installed_fd<0); fd_cloexec=!!(flags&O_CLOEXEC); return 7; }
static void put_unused_fd(unsigned fd) { assert(fd==7&&installed_fd<0); }
static void fd_install(unsigned fd,struct file *file) { assert(fd==7&&installed_fd<0&&!fd_file); installed_fd=(int)fd; fd_file=file; fd_slots[fd]=file; open_bits|=1UL<<fd; if(fd_cloexec) cloexec_bits|=1UL<<fd; task_files.next_fd=fd+1; }
static int filp_close(struct file *file,struct files_struct *files) { assert(files==&task_files&&file==fd_file); ++close_calls; fput(file); fd_file=NULL; installed_fd=-1; return 0; }
static int close_fd(unsigned fd) { assert((int)fd==installed_fd&&fd_file); fd_slots[fd]=NULL; open_bits&=~(1UL<<fd); cloexec_bits&=~(1UL<<fd); return filp_close(fd_file,&task_files); }
static void force_sig(int signal) { assert(signal==SIGKILL); ++signals; }
#include "installation-production.inc"
static int msu_native_root_prepare(struct cred *cred) {
    if(root_prepare_failure) return -EOPNOTSUPP; cred->group_info=&private_groups;
    if(precommit_cancel) installation.value.flags|=MAPLESU_INSTALLATION_PENDING; return 0;
}
static long original_exec(const void *opaque) {
    const struct pt_regs *regs=opaque; ++original_calls;
    assert(current->cred==current->real_cred&&current->cred->group_info==&private_groups);
    assert(current->mm==&old_mm&&current->self_exec_id==10);
    assert(fd_file==&helper_file&&fd_cloexec&&installed_fd==7);
    assert(!strcmp((const char*)regs->regs[0],"/proc/self/fd/7"));
    assert(regs->regs[1]==original_regs.regs[1]&&regs->regs[2]==original_regs.regs[2]);
    assert(regs->sp==original_regs.sp);
    if(change_generation) ++installation.value.record.generation[0];
    if(close_generation) installation.helper_closed=true;
    if(original_mode==1) return -ENOEXEC;
    if(original_mode==2) { ++current->self_exec_id; return -ENOEXEC; }
    struct cred *next=&exec_pool[original_calls-1]; *next=*current->cred; next->refs=2;
    if(post_bad_group) next->group_info=&ordinary_groups;
    msu_dynamic_put_cred(current->cred); msu_dynamic_put_cred(current->real_cred);
    current->cred=current->real_cred=next;
    --old_mm.refs; current->mm=&new_mm;
    new_mm.exe=msu_dynamic_get_file(post_bad_file?&other_file:&helper_file);
    current->self_exec_id+=post_bad_id?2:1;
    if(fd_cloexec) close_fd((unsigned)installed_fd);
    if(reuse_fd) fd_install(7,msu_dynamic_get_file(&other_file));
    return 0;
}
static void setup(void) {
    maplesu_host_instance host={0x1234,0x5678};
    assert(!msu_installation_init(&host,(const unsigned char*)"ABCDEFGHIJKLMNOP"));
    disk_record.magic=0x5349534dU; disk_record.schema=1; disk_record.bytes=sizeof(disk_record);
    disk_record.active=1; disk_record.generation[0]=9; disk_record.publication_phase=16; disk_record.version_published=1;
    original_regs.regs[0]=(unsigned long)helper_name; original_regs.regs[1]=0x123000; original_regs.regs[2]=0x456000;
    original_regs.sp=(unsigned long)(user_stack+sizeof(user_stack));
}
static void assert_unheld(void) { assert(!locks&&!installation.helper_leases&&!fd_file&&installed_fd==-1); }
static int acquire(struct file *file,struct msu_installation_helper_lease **lease,u32 *effects) { return msu_installation_bootstrap_acquire(file,lease,effects); }
int main(int argc,char **argv) {
    assert(argc==2); const char *scenario=argv[1]; setup();
    if(!strcmp(scenario,"drain")) {
        struct msu_installation_helper_lease *lease=NULL; u32 effects=0;
        assert(!acquire(&helper_file,&lease,&effects)&&lease&&installation.helper_leases==1);
        assert(!lease->service&&!lease->epoch&&(effects&MAPLESU_EFFECT_COMMITTED));
        maplesu_installation_state_v3 request=installation.value;
        effects=0; assert(msu_installation_management(MAPLESU_INSTALLATION_REVOKE,&request,&effects)==-EINPROGRESS);
        assert(effects&MAPLESU_EFFECT_PENDING); assert(!installation.value.record.active&&installation.value.flags);
        assert(msu_installation_bootstrap_validate(lease)==-ESTALE);
        assert(helper_inode.denied==2); msu_installation_helper_put(lease); assert(helper_inode.denied==1);
        request=installation.value; effects=0;
        assert(!msu_installation_management(MAPLESU_INSTALLATION_REVOKE,&request,&effects));
        assert(!installation.value.flags&&!installation.helper&&!installation.directory&&!helper_inode.denied);
        assert(helper_file.refs==1&&directory_file.refs==1); assert_unheld(); puts("PASS drain"); return 0;
    }
    if(!strcmp(scenario,"same-generation-revoked")) { installation.value.record.generation[0]=9; }
    if(!strcmp(scenario,"disk-inactive")) disk_record.active=0;
    if(!strcmp(scenario,"disk-generation-zero")) disk_record.generation[0]=0;
    if(!strcmp(scenario,"disk-invalid")) disk_record.magic=0;
    if(!strcmp(scenario,"guard-failure")) guard_failure=1;
    if(!strcmp(scenario,"record-failure")) record_failure=1;
    if(!strcmp(scenario,"getattr-failure")) getattr_failure=1;
    if(!strcmp(scenario,"deny-failure")) deny_failure=1;
    if(!strcmp(scenario,"lease-deny-failure")) {
        struct msu_installation_helper_lease *lease=NULL; u32 effects=0; lease_deny_failure=1;
        assert(acquire(&helper_file,&lease,&effects)==-ETXTBSY&&!lease);
        assert(effects==MAPLESU_EFFECT_COMMITTED&&installation.value.record.active&&installation.helper==&helper_file);
        assert(helper_inode.denied==1&&helper_file.refs==2&&directory_file.refs==2); assert_unheld(); puts("PASS lease-deny-failure"); return 0;
    }
    if(!strcmp(scenario,"wrong-inode")) {
        struct msu_installation_helper_lease *lease=NULL; u32 effects=0;
        assert(acquire(&other_file,&lease,&effects)<0&&!lease&&!effects&&!installation.helper&&!installation.value.record.active);
        assert(helper_file.refs==1&&directory_file.refs==1&&!helper_inode.denied); assert_unheld(); puts("PASS wrong-inode"); return 0;
    }
    if(!strcmp(scenario,"revalidate-generation")) {
        struct msu_installation_helper_lease *lease=NULL; u32 effects=0;
        assert(!acquire(&helper_file,&lease,&effects)); msu_installation_helper_put(lease);
        ++disk_record.generation[0]; effects=0;
        assert(acquire(&helper_file,&lease,&effects)==-ESTALE&&!lease);
        assert((effects&(MAPLESU_EFFECT_COMMITTED|MAPLESU_EFFECT_PENDING))==(MAPLESU_EFFECT_COMMITTED|MAPLESU_EFFECT_PENDING)); assert_unheld(); puts("PASS revalidate-generation"); return 0;
    }
    if(!strcmp(scenario,"validate-revision")) {
        struct msu_installation_helper_lease *lease=NULL; u32 effects=0;
        assert(!acquire(&helper_file,&lease,&effects)); ++installation.value.revision;
        assert(!msu_installation_bootstrap_validate(lease)); msu_installation_helper_put(lease);
        assert_unheld(); puts("PASS validate-revision"); return 0;
    }
    if(!strcmp(scenario,"non-helper")) original_regs.regs[0]=(unsigned long)"/system/bin/sh";
    if(!strcmp(scenario,"non-root")) parent_cred.uid=parent_cred.euid=10001;
    if(!strcmp(scenario,"foreign-ns")) parent_cred.user_ns=&foreign_ns;
    if(!strcmp(scenario,"prepare-failure")) prepare_failure=1;
    if(!strcmp(scenario,"root-prepare-failure")) root_prepare_failure=1;
    if(!strcmp(scenario,"fd-failure")) fd_failure=1;
    if(!strcmp(scenario,"copy-failure")) copy_failure=1;
    if(!strcmp(scenario,"path-failure")) path_failure=1;
    if(!strcmp(scenario,"allocation-failure")) allocation_failure=1;
    if(!strcmp(scenario,"exec-failure")) original_mode=1;
    if(!strcmp(scenario,"exec-negative-changed")) original_mode=2;
    if(!strcmp(scenario,"post-generation")) change_generation=1;
    if(!strcmp(scenario,"post-closed")) close_generation=1;
    if(!strcmp(scenario,"post-file")) post_bad_file=1;
    if(!strcmp(scenario,"post-group")) post_bad_group=1;
    if(!strcmp(scenario,"post-execid")) post_bad_id=1;
    if(!strcmp(scenario,"shared-files")) task_files.count=2;
    if(!strcmp(scenario,"precommit-cancel")) precommit_cancel=1;
    if(!strcmp(scenario,"active-success")) {
        struct msu_installation_helper_lease *lease=NULL; u32 effects=0;
        assert(!acquire(&helper_file,&lease,&effects)); msu_installation_helper_put(lease);
    }
    if(!strcmp(scenario,"fd-reused")) reuse_fd=1;
    long result=999; bool handled=msu_installation_bootstrap_execve(&original_regs,original_exec,&result);
    if(!strcmp(scenario,"non-helper")||!strcmp(scenario,"non-root")||!strcmp(scenario,"foreign-ns")) {
        assert(!handled&&!opens&&!prepares&&!commits&&!original_calls&&!signals); puts("PASS passthrough"); return 0;
    }
    assert(handled);
    if(reuse_fd) { assert(fd_file==&other_file&&installed_fd==7&&close_calls==1); close_fd(7); }
    assert_unheld();
    bool success=!strcmp(scenario,"success")||!strcmp(scenario,"active-success")||reuse_fd;
    bool fatal=!strncmp(scenario,"post-",5)||!strcmp(scenario,"exec-negative-changed");
    if(success) {
        assert(result==0&&original_calls==1&&commits==1&&!signals);
        assert(current->mm==&new_mm&&current->self_exec_id==11&&current->cred->group_info==&private_groups);
        assert(parent_cred.group_info==&ordinary_groups&&parent_cred.refs==2);
        assert(old_mm.refs==0&&new_mm.refs==1&&current->cred->refs==2);
    } else if(fatal) {
        assert(original_calls==1&&signals==1&&commits==1);
    } else if(!strcmp(scenario,"exec-failure")) {
        assert(result==-ENOEXEC&&original_calls==1&&commits==2&&!signals);
        assert(current->cred==&parent_cred&&current->real_cred==&parent_cred&&parent_cred.refs==4);
        assert(current->mm==&old_mm&&old_mm.refs==1&&current->self_exec_id==10);
    } else {
        assert(result<0&&!original_calls&&!commits&&!signals);
        assert(current->cred==&parent_cred&&current->real_cred==&parent_cred&&parent_cred.refs==4&&old_mm.refs==1);
    }
    for(unsigned i=0;i<8;i++) assert(prepared_pool[i].refs==((fatal&&current->cred==&prepared_pool[i])?2:0));
    assert(parent_cred.group_info==&ordinary_groups);
    assert(parent_cred.refs==2+(current->cred==&parent_cred?2:0));
    assert(old_mm.refs==(current->mm==&old_mm?1:0));
    assert(helper_file.refs==1+(installation.helper?1:0)+(current->mm->exe==&helper_file?1:0));
    assert(other_file.refs==1+(current->mm->exe==&other_file?1:0));
    assert(directory_file.refs==1+(installation.directory?1:0));
    assert(!fd_slots[7]&&!(open_bits&(1UL<<7))&&!(cloexec_bits&(1UL<<7))&&!task_files.file_lock);
    if(success) assert(guards==1);
    if(installation.helper) assert(helper_inode.denied==1); else assert(!helper_inode.denied);
    printf("PASS %s result=%" PRId64 " calls=%u commits=%u signals=%u\n",scenario,(int64_t)result,original_calls,commits,signals); return 0;
}
