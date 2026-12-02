/* Kernel-boundary seams only; production functions are inserted verbatim. */
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include "request_protocol.h"
typedef uint64_t u64;
typedef uint32_t u32;
typedef uint8_t u8;
#undef EOPNOTSUPP
#define EOPNOTSUPP 95
#undef ESTALE
#define ESTALE 116
#define CONFIG_TASKS_RCU 1
#define MSU_MANAGEMENT_RESIDENT_TEXT_OWNER 1
#define MSU_MANAGEMENT_SLOTS 64U
#define MSU_RUNTIME_SERVICE_EARLY_HELPER 2
#define MSU_MANAGEMENT_VMALLOC 0
#define KPROBE_TEXT_OWNER_RETAINED 1U
#define KPROBE_TEXT_OWNER_WRITTEN 2U
#define KPROBE_TEXT_OWNER_RELEASED 4U
#define KPROBE_TEXT_OWNER_DISABLED 8U
#define KPROBE_TEXT_OWNER_ATTEMPTED 16U
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, value) ((x) = (value))
struct mutex { int unused; };
struct work_struct { int unused; };
struct module { int references; };
struct kprobe { bool disabled; };
struct msu_runtime_service {
    struct mutex operation;
    const void *lifecycle_owner;
    unsigned operations;
    int kind;
    bool active, sealed, factory_owned;
};
struct msu_management_session { u32 epoch; };
struct msu_publication;
struct msu_management_resource {
    struct msu_management_session *session;
    struct msu_runtime_service *service;
    struct msu_publication *publication;
    void *address;
    u64 handle;
    u32 uploaded, bytes, pages;
    int backend;
    bool reserved, consumed, quarantined;
};
struct msu_shared_bool { struct msu_runtime_service *service; u64 id, published_address; };
struct msu_publication_member {
    struct msu_management_resource *resource;
    struct msu_shared_bool *shared_bool;
    u32 role;
};
struct msu_publication {
    struct mutex operation;
    struct work_struct cleanup;
    struct msu_management_session *session;
    struct msu_runtime_service *service;
    maplesu_publication_control_v3 *control;
    struct msu_publication_member members[MSU_MANAGEMENT_SLOTS];
    u64 id, entry;
    u32 epoch, count, references, original, branch;
    void *private_return_pool;
    u32 private_return_count;
    struct module *target_module;
    u64 private_actor_target, private_actor_allocation;
    u32 private_actor_kcfi;
    bool private_actor_attached;
    bool reserved, canceled, ever_exposed, enabled, entry_restored;
    bool retire_requested, payload_released, quarantined;
    bool entry_drained, gate_drained;
    bool native_text_owned, text_owned;
};
static struct { bool ready; struct msu_publication publications[MSU_MANAGEMENT_SLOTS]; } management;
static struct mutex msu_management_lock, kprobe_mutex, text_mutex;
static struct msu_runtime_service service;
static struct msu_management_resource resource;
static struct module target_module;
static struct kprobe fixture_probe;
static struct msu_publication *publication;
static unsigned checks, raw_depth, mutex_count, cpu_depth, lookup_calls, alloc_calls;
static unsigned patch_calls, resource_frees, control_frees, unexposed_frees, queued;
static unsigned grace_calls, task_grace_calls;
static struct mutex *mutexes[8];
static bool probe_present, write_on_error, lifetime_ok = true;
static int patch_error, read_error, construction_error, rendezvous_error;
static int resource_permission_error, control_permission_error;
static u32 entry_word, code_words[8];
static maplesu_publication_control_v3 control_page;
static const int lifecycle_cookie = 42;
enum { EV_RO=1, EV_X, EV_PATCH_BRANCH, EV_PATCH_ORIGINAL, EV_CPU_GRACE,
       EV_TASK_GRACE, EV_RESOURCE_FREE, EV_CONTROL_FREE, EV_MODULE_PUT, EV_UNEXPOSED, EV_QUEUE };
static unsigned events[128], event_count;
static void event(unsigned value) { if (event_count == 128) abort(); events[event_count++] = value; }
static void require(bool condition, const char *message) {
    if (!condition) { fprintf(stderr, "kernel seam: %s\n", message); abort(); }
}
#define CHECK(value) do { ++checks; if (!(value)) { fprintf(stderr, "line %d: %s\n", __LINE__, #value); return 1; } } while (0)
#define raw_spin_lock_irqsave(lock, flags) do { (void)(lock); require(!raw_depth, "nested raw lock"); ++raw_depth; (flags)=0; } while (0)
#define raw_spin_unlock_irqrestore(lock, flags) do { (void)(lock); (void)(flags); require(raw_depth==1, "raw unlock"); --raw_depth; } while (0)
static bool held(struct mutex *lock) { for(unsigned i=0;i<mutex_count;i++) if(mutexes[i]==lock) return true; return false; }
static void mutex_lock(struct mutex *lock) {
    require(!raw_depth && !held(lock), "sleeping or recursive mutex");
    if (lock==&kprobe_mutex) require(!held(&text_mutex) && !cpu_depth, "kprobe lock order");
    if (lock==&text_mutex) require(held(&kprobe_mutex) && cpu_depth==1, "text lock order");
    mutexes[mutex_count++]=lock;
}
static void mutex_unlock(struct mutex *lock) { require(mutex_count && mutexes[mutex_count-1]==lock, "mutex unlock order"); --mutex_count; }
static void cpus_read_lock(void) { require(held(&kprobe_mutex) && !cpu_depth, "cpu lock order"); ++cpu_depth; }
static void cpus_read_unlock(void) { require(held(&kprobe_mutex) && !held(&text_mutex) && cpu_depth==1, "cpu unlock order"); --cpu_depth; }
static struct kprobe *get_kprobe(void *entry) { require(held(&kprobe_mutex), "probe registry lock"); require(entry==&entry_word, "probe entry"); return probe_present ? &fixture_probe : NULL; }
static int copy_from_kernel_nofault(void *to,const void *from,size_t bytes) { if(read_error) return read_error; memcpy(to,from,bytes); return 0; }
static int aarch64_insn_patch_text(void **addresses,u32 *instructions,int count) {
    require(held(&kprobe_mutex) && held(&text_mutex) && cpu_depth==1, "patch lock order");
    require(count==1 && addresses[0]==&entry_word, "patch target");
    ++patch_calls; event(instructions[0]==publication->branch ? EV_PATCH_BRANCH : EV_PATCH_ORIGINAL);
    if(!patch_error || write_on_error) entry_word=instructions[0];
    return patch_error;
}
static int msu_management_check(struct msu_management_session *session) { (void)session; return construction_error; }
static bool msu_management_code_available(void) { return true; }
static bool msu_management_sleepable(void) { return true; }
static bool msu_management_host_matches(maplesu_host_instance host) { return host.low==1 && host.high==2; }
static struct msu_runtime_service *msu_runtime_service_find(u64 id) { ++lookup_calls; return id==7 ? &service : NULL; }
static bool msu_runtime_service_live(struct msu_runtime_service *value) { return value==&service && value->active; }
static bool msu_runtime_service_entry(struct msu_runtime_service *value,u64 entry) { return value==&service && entry==(uintptr_t)&entry_word; }
static int msu_management_construction_check(struct msu_management_session *session,struct msu_runtime_service *value) { (void)session;(void)value;return construction_error; }
static bool msu_management_construction_live(struct msu_management_session *session,struct msu_runtime_service *value) { (void)session;return !construction_error && value==&service && value->active; }
static bool msu_publication_lifetime_valid(struct msu_publication *value) { return value==publication && lifetime_ok; }
static int msu_management_alloc_domain(struct msu_management_session *session,struct msu_runtime_service *value,const maplesu_management_v3 *operation,maplesu_response_owner_v3 *response) {
    (void)session;require(value==&service && held(&service.operation), "allocator service ownership");
    require(operation->length==32 && operation->flags==MAPLESU_MANAGEMENT_ALLOC_CODE, "allocator input");
    ++alloc_calls;response->result=(uintptr_t)code_words;response->metadata_address=9;return 0;
}
static int set_memory_ro(uintptr_t address,int pages) { (void)address;(void)pages;event(EV_RO);return 0; }
static int set_memory_x(uintptr_t address,int pages) { (void)address;(void)pages;event(EV_X);return 0; }
static int set_memory_nx(uintptr_t address,int pages) {
    (void)pages;
    if(address==(uintptr_t)code_words) return resource_permission_error;
    if(address==(uintptr_t)&control_page) return control_permission_error;
    return 0;
}
static int set_memory_rw(uintptr_t address,int pages) { (void)address;(void)pages;return 0; }
static void flush_icache_range(uintptr_t first,uintptr_t end) { (void)first;(void)end; }
static int msu_shared_bool_acquire_domain(struct msu_management_session *session,struct msu_runtime_service *value,u64 id,u64 address,void *out) { (void)session;(void)value;(void)id;(void)address;(void)out;return 0; }
static int msu_shared_bool_put(struct msu_shared_bool *shared,u32 *effects) { (void)shared;(void)effects;return 0; }
static int msu_publication_release_unexposed(struct msu_publication *value,u32 *effects) {
    require(!value->ever_exposed, "unexposed release after exposure");
    ++unexposed_frees;event(EV_UNEXPOSED);value->canceled=true;value->payload_released=true;*effects|=MAPLESU_EFFECT_RELEASED;return 0;
}
static bool owned(void) { return publication->text_owned || publication->native_text_owned; }
static void msu_management_resource_free(struct msu_management_resource *value) {
    require(value==&resource && publication->entry_restored && publication->entry_drained && publication->gate_drained, "resource freed before drains");
    require(!publication->references && !publication->private_return_count, "resource freed with active readers");
    ++resource_frees;event(EV_RESOURCE_FREE);
}
static void vfree(void *memory) { require(memory==&control_page, "control free address");++control_frees;event(EV_CONTROL_FREE); }
static void msu_private_actor_release(struct msu_publication *value) { (void)value; }
static void module_put(struct module *module) { require(module->references==1 && publication->entry_drained && publication->gate_drained && !publication->references && !publication->private_return_count, "module lease premature release");--module->references;event(EV_MODULE_PUT); }
static void kfree(void *memory) { free(memory); }
static void schedule_work(struct work_struct *work) { (void)work;++queued;event(EV_QUEUE); }
static int schedule_on_each_cpu(void (*callback)(struct work_struct *)) { ++grace_calls;event(EV_CPU_GRACE);callback(NULL);return rendezvous_error; }
static void synchronize_rcu_tasks(void) { ++task_grace_calls;event(EV_TASK_GRACE); }
// EXACT_PRODUCTION

static void reset(void) {
    memset(&management,0,sizeof(management));memset(&service,0,sizeof(service));memset(&resource,0,sizeof(resource));
    publication=&management.publications[0];management.ready=true;service.active=true;service.kind=1;service.lifecycle_owner=&lifecycle_cookie;
    publication->service=&service;publication->id=11;publication->reserved=true;publication->entry=(uintptr_t)&entry_word;
    publication->original=0xd503201fU;publication->branch=0x14000008U;entry_word=publication->original;
    publication->count=1;publication->members[0].resource=&resource;publication->members[0].role=MAPLESU_PUBLICATION_GATE_CODE;
    publication->control=&control_page;
    resource.service=&service;resource.publication=publication;resource.address=code_words;resource.pages=1;resource.bytes=resource.uploaded=sizeof(code_words);
    target_module.references=1;publication->target_module=&target_module;
    probe_present=write_on_error=false;fixture_probe.disabled=false;lifetime_ok=true;
    patch_error=read_error=construction_error=rendezvous_error=0;
    resource_permission_error=control_permission_error=0;
    checks=raw_depth=mutex_count=cpu_depth=lookup_calls=alloc_calls=patch_calls=resource_frees=control_frees=unexposed_frees=queued=grace_calls=task_grace_calls=event_count=0;
}
static int event_position(unsigned value) { for(unsigned i=0;i<event_count;i++) if(events[i]==value) return (int)i;return -1; }
static int publish(maplesu_response_owner_v3 *response) { memset(response,0,sizeof(*response));return msu_publication_publish(NULL,publication,response); }
static int retire(maplesu_response_owner_v3 *response) { memset(response,0,sizeof(*response));return msu_publication_retire(publication,NULL,response); }
int main(int argc,char **argv) {
    reset();CHECK(argc==2);maplesu_response_owner_v3 response={0};const char *name=argv[1];
    if(!strcmp(name,"construction")) {
        maplesu_host_instance host={1,2};
        publication->reserved=false;
        int error=msu_runtime_service_alloc(&host,7,&lifecycle_cookie,32,true,(uintptr_t)&entry_word,&response);
        printf("construction=%d publication=%d lookup=%u allocator=%u\n",error,!!(msu_management_capabilities()&MAPLESU_CAP_PUBLICATION),lookup_calls,alloc_calls);
        CHECK(error==0 && response.status==0);CHECK(alloc_calls==1 && lookup_calls==1);
        CHECK(response.result==(uintptr_t)code_words && response.metadata_address==9);
        CHECK(!service.operations && service.factory_owned && !mutex_count);
    } else if(!strcmp(name,"publish-retire")) {
        CHECK(publish(&response)==0);CHECK(publication->enabled && publication->ever_exposed && owned());
        CHECK(entry_word==publication->branch && response.result==4);
        CHECK((response.metadata_length&(MAPLESU_EFFECT_WRITTEN|MAPLESU_EFFECT_PUBLICATION_PUBLISHED|MAPLESU_EFFECT_PUBLICATION_RETAINED))==(MAPLESU_EFFECT_WRITTEN|MAPLESU_EFFECT_PUBLICATION_PUBLISHED|MAPLESU_EFFECT_PUBLICATION_RETAINED));
        CHECK(event_position(EV_RO)<event_position(EV_X) && event_position(EV_X)<event_position(EV_PATCH_BRANCH));
        CHECK(retire(&response)==0);CHECK(entry_word==publication->original && !publication->enabled && !owned());
        CHECK(publication->payload_released && resource_frees==1 && control_frees==1 && target_module.references==0);
        CHECK(grace_calls==2 && task_grace_calls==2 && event_position(EV_PATCH_ORIGINAL)<event_position(EV_CPU_GRACE));
        CHECK(event_position(EV_TASK_GRACE)<event_position(EV_RESOURCE_FREE) && event_position(EV_RESOURCE_FREE)<event_position(EV_MODULE_PUT));
    } else if(!strcmp(name,"claim-write-error")) {
        patch_error=-EIO;write_on_error=true;CHECK(publish(&response)==-EIO);
        CHECK(entry_word==publication->branch && publication->ever_exposed && owned());
        CHECK(!publication->enabled && publication->retire_requested && queued==1 && !unexposed_frees && !resource_frees);
        CHECK((response.metadata_length&(MAPLESU_EFFECT_TEXT_ATTEMPTED|MAPLESU_EFFECT_WRITTEN|MAPLESU_EFFECT_PUBLICATION_RETAINED|MAPLESU_EFFECT_PENDING))==(MAPLESU_EFFECT_TEXT_ATTEMPTED|MAPLESU_EFFECT_WRITTEN|MAPLESU_EFFECT_PUBLICATION_RETAINED|MAPLESU_EFFECT_PENDING));
        patch_error=0;write_on_error=false;CHECK(retire(&response)==0);CHECK(resource_frees==1 && !owned() && target_module.references==0);
    } else if(!strcmp(name,"claim-no-write-error")) {
        patch_error=-EIO;CHECK(publish(&response)==-EIO);
        CHECK(entry_word==publication->original && publication->ever_exposed && owned());
        CHECK(!publication->enabled && publication->retire_requested && queued==1 && !unexposed_frees && !resource_frees);
        CHECK((response.metadata_length&MAPLESU_EFFECT_TEXT_ATTEMPTED) && !(response.metadata_length&MAPLESU_EFFECT_WRITTEN));
        patch_error=0;CHECK(retire(&response)==0);CHECK(resource_frees==1 && !owned() && target_module.references==0);
    } else if(!strcmp(name,"existing-probe") || !strcmp(name,"disabled-probe")) {
        probe_present=true;fixture_probe.disabled=!strcmp(name,"disabled-probe");CHECK(publish(&response)==-EBUSY);
        CHECK(!patch_calls && entry_word==publication->original && !publication->ever_exposed && !owned());
        CHECK(unexposed_frees==1 && !resource_frees && !queued);
    } else if(!strcmp(name,"later-probe")) {
        CHECK(publish(&response)==0);probe_present=true;fixture_probe.disabled=true;unsigned writes=patch_calls;
        CHECK(retire(&response)==-EBUSY);CHECK(entry_word==publication->branch && patch_calls==writes);
        CHECK(owned() && !publication->entry_restored && !resource_frees && !grace_calls && target_module.references==1);
        CHECK(response.metadata_length&MAPLESU_EFFECT_PENDING);probe_present=false;CHECK(retire(&response)==0);
        CHECK(entry_word==publication->original && resource_frees==1 && target_module.references==0);
    } else if(!strcmp(name,"references") || !strcmp(name,"private-return")) {
        CHECK(publish(&response)==0);if(!strcmp(name,"references")) publication->references=1;else publication->private_return_count=1;
        CHECK(retire(&response)==-EINPROGRESS);CHECK(entry_word==publication->original && publication->entry_drained && !publication->gate_drained);
        CHECK(owned() && !resource_frees && target_module.references==1 && grace_calls==1 && task_grace_calls==1);
        publication->references=publication->private_return_count=0;CHECK(retire(&response)==0);
        CHECK(!owned() && resource_frees==1 && target_module.references==0 && grace_calls==2 && task_grace_calls==2);
    } else if(!strcmp(name,"grace-error")) {
        CHECK(publish(&response)==0);rendezvous_error=-EIO;CHECK(retire(&response)==-EIO);
        CHECK(owned() && !publication->entry_drained && !resource_frees && target_module.references==1);
        rendezvous_error=0;CHECK(retire(&response)==0);CHECK(resource_frees==1 && !owned() && target_module.references==0);
    } else if(!strcmp(name,"resource-release-error")) {
        CHECK(publish(&response)==0);resource_permission_error=-EIO;int first=retire(&response);
        CHECK(first==-EIO && publication->quarantined && resource.quarantined && resource.consumed);
        CHECK((response.metadata_length&(MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_QUARANTINED))==(MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_QUARANTINED));
        CHECK(!publication->payload_released && !resource_frees && !control_frees && target_module.references==1);
        CHECK(resource.address==code_words && publication->members[0].resource==&resource && publication->control==&control_page);
        resource_permission_error=0;int follow=retire(&response);CHECK(follow<0);
        CHECK((response.metadata_length&(MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_QUARANTINED))==(MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_QUARANTINED));
        CHECK(!resource_frees && !control_frees && target_module.references==1 && !publication->payload_released);
        printf("first=%d follow=%d quarantined=%d resourceFree=%u modulePins=%d\n",first,follow,publication->quarantined,resource_frees,target_module.references);
    } else if(!strcmp(name,"control-release-error")) {
        CHECK(publish(&response)==0);control_permission_error=-EIO;int first=retire(&response);
        CHECK(first==-EIO && publication->quarantined && !publication->payload_released);
        CHECK((response.metadata_length&(MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_QUARANTINED))==(MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_QUARANTINED));
        CHECK(resource_frees==1 && !control_frees && target_module.references==1 && !publication->members[0].resource);
        CHECK(!resource.address && publication->control==&control_page);
        control_permission_error=0;int follow=retire(&response);CHECK(follow<0);
        CHECK((response.metadata_length&(MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_QUARANTINED))==(MAPLESU_EFFECT_PENDING|MAPLESU_EFFECT_QUARANTINED));
        CHECK(resource_frees==1 && !control_frees && target_module.references==1 && !publication->payload_released);
        printf("first=%d follow=%d quarantined=%d resourceFree=%u modulePins=%d\n",first,follow,publication->quarantined,resource_frees,target_module.references);
    } else { fprintf(stderr,"unknown case: %s\n",name);return 2; }
    CHECK(!raw_depth && !mutex_count && !cpu_depth);printf("%s: %u checks PASS\n",name,checks);return 0;
}
