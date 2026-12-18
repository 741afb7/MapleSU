#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cerrno>
#include "request_protocol.h"
using u32=uint32_t; using u64=uint64_t;
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,v) ((x)=(v))
#define raw_spin_lock_irqsave(lock,irq) do {(irq)=0;} while(0)
#define raw_spin_unlock_irqrestore(lock,irq) do {(void)(irq);} while(0)
#define GFP_KERNEL 0
#define MSU_MANAGEMENT_SLOTS 4
#define MSU_SU_REGISTRY_MAX_UIDS 8
#define MSU_SU_GATE_BYTES 1024
#define MSU_SU_PAYLOAD_BYTES 64
#define MSU_SU_ACCESS 3
#define MSU_SU_STAT 2
#define MSU_RUNTIME_SERVICE_EARLY_HELPER 2
struct mutex {};
static void mutex_lock(mutex*){} static void mutex_unlock(mutex*){}
struct work_struct { bool queued; };
struct delayed_work { work_struct work; };
static unsigned scheduled;
static int schedule_work(work_struct *w){w->queued=true;return 1;}
static int schedule_delayed_work(delayed_work *w,int){w->work.queued=true;++scheduled;return 1;}
static void cancel_work_sync(work_struct *w){w->queued=false;}
static int msecs_to_jiffies(int v){return v;}
static bool in_nmi(){return false;} static bool sleepable(){return true;}
static bool msu_management_sleepable(){return true;}
static void pr_warn(const char*,...){}
struct msu_runtime_service {u64 id;void *lifecycle_owner;unsigned operations,helper_sessions,kind;bool active,aborting,discarded,factory_owned;mutex operation;};
struct msu_publication {msu_runtime_service *service;void *session,*control;unsigned references;bool reserved,ever_exposed,enabled,retire_requested,entry_restored,payload_released,quarantined,canceled;mutex operation;work_struct cleanup;};
struct msu_management_resource {msu_runtime_service *service;msu_publication *publication;void *address;bool reserved,quarantined;};
struct msu_shared_bool {msu_runtime_service *service;void *address,*creator;unsigned references;bool creator_reference,quarantined;mutex operation;};
struct msu_management_session {bool helper;msu_runtime_service *service;};
static struct {bool ready;msu_runtime_service service;msu_publication publications[4];msu_management_resource resources[4];msu_shared_bool shared_bools[4];msu_management_session *sessions[4];} management;
static int msu_management_lock,msu_su_runtime_lock;
static mutex msu_su_runtime_mutex;
struct hook {u64 entry;u32 kind,argument_register;bool syscall_frame;};
struct msu_su_runtime_entry {hook target;u64 gate,gate_handle,payload,payload_handle,publication;u32 original,prefix;};
static struct {maplesu_host_instance host;bool initialized,bound,closed,started,published,work_initialized,installation_closed,start_pending;u32 producers,count;u64 service,installation_fence,start_fence,start_device,start_inode;unsigned char generation[16],start_generation[16];int provider,authority,target_error,cleanup_error,start_error,mount_source_error;void *mount_source;msu_su_runtime_entry entries[2];maplesu_response_owner_v3 last_operation;delayed_work start_work;} runtime;
static maplesu_installation_state_v3 installed;
static bool host_equal(const maplesu_host_instance *h){return !std::memcmp(h,&runtime.host,sizeof(*h));}
static bool msu_management_host_matches(maplesu_host_instance h){return host_equal(&h);}
static msu_runtime_service *msu_runtime_service_find(u64 id){return management.service.id==id?&management.service:nullptr;}
static void msu_management_detach_locked(msu_management_session*){}
static void msu_runtime_construction_unlock(msu_runtime_service *s){--s->operations;}
static int release_error;
static int msu_management_release(msu_management_resource *r,u32 *e){if(release_error)return release_error;r->address=nullptr;*e|=MAPLESU_EFFECT_RELEASED;return 0;}
static int msu_shared_bool_free(msu_shared_bool *s,u32*){s->address=nullptr;s->references=0;s->creator_reference=false;return 0;}
static int msu_shared_bool_drop_creator(msu_shared_bool *s,void*,u32 *e){return msu_shared_bool_free(s,e);}
static int msu_publication_release_unexposed(msu_publication *p,u32*){p->canceled=p->payload_released=true;p->control=nullptr;return 0;}
// MANAGEMENT_REVOKE
// MANAGEMENT_ABORT
static int producer_begin(){++runtime.producers;return 0;} static void producer_end(){--runtime.producers;}
static int reads,identity_change_at,observed_error,publish_error_at,publishes,creates,uploads,traces,closes;
static bool close_on_publish;
static int msu_installation_read(maplesu_installation_state_v3 *i){++reads;*i=installed;if(reads==identity_change_at)++i->record.generation[0];return 0;}
static u32 *kvmalloc_array(unsigned n,size_t s,int){return static_cast<u32*>(std::calloc(n,s));} static void kvfree(void *p){std::free(p);}
static int msu_task_profile_trace_open(){++traces;return 0;} static int msu_task_profile_trace_close(){++closes;return 0;}
static int msu_su_durable_authority_load(int*,u32*,u32,u32 *count){*count=0;return 0;}
static int msu_su_observed_start(int,u32*,u32){return observed_error;}
static int msu_su_nonroot_mount_source_refresh(void*){return 0;}
static int create_entries(){++creates;runtime.service=++management.service.id;management.service.active=true;management.service.discarded=false;runtime.count=2;return 0;}
static int msu_runtime_service_alloc(const maplesu_host_instance*,u64,const void*,u32,bool,u64,maplesu_response_owner_v3 *r){r->metadata_address=1;r->result=0x10000;return 0;}
static maplesu_publication_control_v3 control;
static unsigned prepared;
static int msu_runtime_service_prepare(const maplesu_host_instance*,u64,const void*,maplesu_publication_prepare_v3 *d,maplesu_publication_member_v3*,maplesu_response_owner_v3 *r){control.entry_address=d->entry_address;control.payload_entry=d->payload_entry;r->result=++prepared;r->metadata_address=(uintptr_t)&control;auto &p=management.publications[(prepared-1)%4];p={};p.service=&management.service;p.reserved=true;return 0;}
static int copy_from_kernel_nofault(void *o,const void *i,size_t n){std::memcpy(o,i,n);return 0;}
static int msu_su_gate_build(u32*,u32,u64,maplesu_publication_control_v3*,u32,u32,u32 *w){*w=4;return 0;}
static int msu_su_syscall_gate_build(u32 *o,u32 c,u64 b,maplesu_publication_control_v3 *p,u32 i,u32 q,u32,u32 *w){return msu_su_gate_build(o,c,b,p,i,q,w);}
static int msu_su_payload_build(u32*,u32,u64,u64){return 0;}
static int msu_runtime_service_write(const maplesu_host_instance*,u64,const void*,u64,u32,const void*,u32,maplesu_response_owner_v3 *r){++uploads;r->metadata_length=MAPLESU_EFFECT_WRITTEN;return 0;}
static int msu_su_runtime_before(){return 0;}
static int msu_runtime_service_publish(const maplesu_host_instance *h,u64 id,const void*,u64 p,maplesu_response_owner_v3 *r){++publishes;if(publishes==publish_error_at){u32 e;msu_runtime_service_revoke(h,id,&e);r->metadata_length=e;return r->status=-EIO;}management.publications[(p-1)%4].ever_exposed=true;if(close_on_publish)runtime.closed=true;return 0;}
// FACTORY_UPLOAD
// FACTORY_DRAIN
// FACTORY_START
#define CHECK(x) do {++checks;if(!(x)){std::fprintf(stderr,"line %d: %s; start=%d cleanup=%d service=%llu published=%d creates=%d publishes=%d scheduled=%u\n",__LINE__,#x,runtime.start_error,runtime.cleanup_error,(unsigned long long)runtime.service,runtime.published,creates,publishes,scheduled);return 1;}}while(0)
static void reset(){runtime={};management={};installed={};runtime.host.low=1;runtime.initialized=runtime.bound=runtime.work_initialized=true;runtime.service=management.service.id=1;runtime.count=2;runtime.entries[0].target.entry=0x1000;runtime.entries[1].target.entry=0x2000;management.ready=true;management.service.lifecycle_owner=&runtime;management.service.active=true;installed.host=runtime.host;installed.record.active=1;installed.record.generation[0]=1;installed.device=3;installed.inode=4;reads=identity_change_at=observed_error=publishes=creates=uploads=traces=closes=prepared=scheduled=release_error=0;publish_error_at=2;close_on_publish=false;}
static void drain(){for(auto &p:management.publications){if(p.reserved){p.payload_released=p.entry_restored=p.canceled=true;p.references=0;p.control=nullptr;p.cleanup.queued=false;}}}
int main(){unsigned checks=0;
 reset();CHECK(msu_su_runtime_start(false)==-EIO);CHECK(runtime.last_operation.status==-EIO);CHECK(runtime.service==1&&!runtime.published);const auto first_scheduled=scheduled;CHECK(msu_su_runtime_start(false)==-EINPROGRESS);CHECK(creates==0&&publishes==2);drain();publish_error_at=0;CHECK(msu_su_runtime_start(false)==0);CHECK(first_scheduled==1);CHECK(runtime.started&&runtime.published&&runtime.service==2);CHECK(creates==1&&publishes==4&&runtime.producers==0);CHECK(!runtime.start_pending);CHECK(msu_su_runtime_start(true)==-ESTALE);CHECK(creates==1&&publishes==4);
 reset();CHECK(msu_su_runtime_start(false)==-EIO);drain();management.publications[0].quarantined=true;CHECK(msu_su_runtime_start(true)==-EINPROGRESS);CHECK(runtime.service==1&&creates==0&&!runtime.start_pending);
 reset();CHECK(msu_su_runtime_start(false)==-EIO);drain();++installed.record.generation[0];CHECK(msu_su_runtime_start(true)==-ESTALE);CHECK(runtime.service==1&&creates==0&&!runtime.start_pending);publish_error_at=0;CHECK(msu_su_runtime_start(false)==0);CHECK(runtime.published&&creates==1);
 reset();CHECK(msu_su_runtime_start(false)==-EIO);drain();runtime.closed=true;CHECK(msu_su_runtime_start(true)==-ESHUTDOWN);CHECK(runtime.service==1&&creates==0&&!runtime.start_pending);
 reset();identity_change_at=2;publish_error_at=0;CHECK(msu_su_runtime_start(false)==-ESTALE);CHECK(!runtime.started&&!runtime.published&&runtime.service==1);CHECK(runtime.start_pending);drain();identity_change_at=0;CHECK(msu_su_runtime_start(true)==0);CHECK(runtime.published&&creates==1);
 reset();runtime.installation_closed=true;auto &r=management.resources[0];r.service=&management.service;r.address=(void*)1;r.reserved=true;release_error=-EIO;CHECK(msu_su_runtime_start(false)==-EIO);CHECK(runtime.service==1&&creates==0&&!runtime.start_pending);
 reset();observed_error=-EAGAIN;CHECK(msu_su_runtime_start(false)==-EAGAIN);CHECK(runtime.start_pending&&scheduled==1&&publishes==0);
 reset();for(auto &p:management.publications){p={};}management.publications[0].service=&management.service;management.publications[0].reserved=management.publications[0].ever_exposed=true;drain();u32 effects=0;CHECK(msu_runtime_service_abort_unexposed(&runtime.host,1,&runtime,&effects)==0);CHECK(effects&MAPLESU_EFFECT_RELEASED);CHECK(!(effects&MAPLESU_EFFECT_PENDING));
 std::printf("PASS checks=%u actual factory upload/start and management cleanup\n",checks);return 0;}
