"""Replay exact UID sync/readback error functions and verify diagnostic ownership.

Native credentials, installation/provider and VFS remain explicit fixtures.
The complete dispatcher and kernel ABI are compiled by the component build.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[5]
COMMON = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include "request_protocol.h"
typedef uint32_t u32;
typedef uint64_t u64;
#ifndef ESTALE
#define ESTALE 116
#endif
#ifndef EUCLEAN
#define EUCLEAN 117
#endif
#ifndef EINPROGRESS
#define EINPROGRESS 115
#endif
#define GFP_KERNEL 0
#define READ_ONCE(x) (x)
#define MSU_DYN_FIELD(object,type,member) ((object)->member)
static struct { int pid; } task={731};
#define current (&task)
static bool msu_runtime_layout_ready(void) {return true;}
static char logs[32768];
static void fixture_log(const char *format, ...) {
 va_list ap; va_start(ap,format);
 size_t used=strlen(logs);vsnprintf(logs+used,sizeof(logs)-used,format,ap);va_end(ap);
}
#define pr_warn(...) fixture_log(__VA_ARGS__)
static unsigned checks,failures;
#define CHECK(x) do { ++checks; if(!(x)){++failures;fprintf(stderr,"FAIL %u: %s\n",__LINE__,#x);} }while(0)
static unsigned allocation_calls,allocation_fail_at,allocation_live;
static void *fixture_allocate(size_t n,bool zero) {
 ++allocation_calls;if(allocation_fail_at==allocation_calls)return NULL;
 void *p=zero?calloc(1,n):malloc(n);if(p)++allocation_live;return p;
}
static void fixture_free(void *p) {if(p){CHECK(allocation_live>0);--allocation_live;free(p);}}
static void *kzalloc(size_t n,int flags) {(void)flags;return fixture_allocate(n,true);}
static void kfree(void *p) {fixture_free(p);}
static void reset_allocations(void) {CHECK(!allocation_live);allocation_calls=allocation_fail_at=0;}
static void expect(const char *stage) {
 CHECK(strstr(logs,"MapleSU native UID")!=NULL); CHECK(strstr(logs,stage)!=NULL);
 CHECK(strstr(logs,"3735928559")==NULL);CHECK(strstr(logs,"deadbeef")==NULL);
}
@@STRUCTS@@
'''

MANAGEMENT = r'''
struct msu_management_session { int unused; };
static struct { bool ready; } management={true};
static int native_error, native_bad_receipt, acquire_error, stage_mode;
static int copy_from_error,range_error,allocation_error,record_error,check_error,copy_to_error;
static unsigned calls,put_calls;
struct msu_su_runtime_readback {int unused;};
static struct msu_su_runtime_readback view;
static struct msu_su_observed_sync_receipt expected_detail;
static maplesu_uid_metadata_v3 expected_metadata;
static maplesu_response_owner_v3 expected_native;
static int msu_management_validate_credentials(void *s) {(void)s;return 0;}
static int msu_su_runtime_sync_held(u32 uid,maplesu_response_owner_v3 *r,int(*v)(void*),void *s,struct msu_su_observed_sync_receipt *d) {
 (void)uid;(void)v;(void)s;++calls;*r=expected_native;*d=expected_detail;r->status=native_error;
 if(native_bad_receipt)r->metadata_version=1;
 return native_error;
}
static void *msu_management_user_pointer(u64 p) {return (void*)(uintptr_t)p;}
static int copy_from_user_nofault(void *to,const void *from,size_t n) {if(copy_from_error)return 1;memcpy(to,from,n);return 0;}
static bool msu_management_user_range(u64 p,size_t n) {(void)p;(void)n;return !range_error;}
static int msu_su_runtime_readback_acquire(int(*v)(void*),void*s,struct msu_su_runtime_readback **out,maplesu_uid_metadata_v3 *m,maplesu_response_owner_v3*r) {
 (void)v;(void)s;++calls;*r=expected_native;r->status=acquire_error;
 if(acquire_error)return acquire_error;*out=stage_mode==1?NULL:&view;*m=expected_metadata;return 0;
}
static void *kvmalloc(size_t n,int flags) {(void)flags;return allocation_error?NULL:fixture_allocate(n,false);}
static void kvfree(void *p) {fixture_free(p);}
static void msu_su_runtime_readback_put(struct msu_su_runtime_readback *p) {CHECK(p==&view);++put_calls;}
static int msu_su_runtime_readback_record(struct msu_su_runtime_readback*v,u32 i,maplesu_uid_record_v3*r) {(void)v;(void)i;memset(r,0,sizeof(*r));r->full_uid=110499;return record_error;}
static int msu_management_check(struct msu_management_session *s) {(void)s;return check_error;}
static int copy_to_user_nofault(void *to,const void *from,size_t n) {if(copy_to_error)return 1;memcpy(to,from,n);return 0;}
@@FUNCTIONS@@
static void reset(void) {
 reset_allocations();
 memset(logs,0,sizeof(logs));memset(&expected_native,0,sizeof(expected_native));memset(&expected_detail,0,sizeof(expected_detail));
 memset(&expected_metadata,0,sizeof(expected_metadata));native_error=native_bad_receipt=acquire_error=stage_mode=0;
 copy_from_error=range_error=allocation_error=record_error=check_error=copy_to_error=0;calls=put_calls=0;
 expected_metadata.schema=MAPLESU_UID_SNAPSHOT_SCHEMA;expected_metadata.record_bytes=sizeof(maplesu_uid_record_v3);
 expected_metadata.content_revision=9;expected_metadata.host.low=1;expected_metadata.host.high=2;
}
int main(void) {
 struct msu_management_session s={0};maplesu_response_owner_v3 out={0};
 maplesu_uid_readback_v3 descriptor={0};unsigned char destination[4096];
 maplesu_management_v3 op={0};op.host.low=1;op.host.high=2;op.data_user=(u64)(uintptr_t)&descriptor;
 descriptor.capacity=4;descriptor.destination_user=(u64)(uintptr_t)destination;
 reset();memset(&out,0xa5,sizeof(out));maplesu_response_owner_v3 original=out;allocation_fail_at=1;
 CHECK(msu_management_runtime_uid_sync(&s,110499,&out)==-ENOMEM);
 CHECK(!calls&&allocation_calls==1&&!allocation_live&&!memcmp(&out,&original,sizeof(out))&&!logs[0]);
 reset();native_error=-EPERM;expected_native.result=3735928559ULL;expected_native.metadata_address=3735928559ULL;
 expected_native.metadata_length=MAPLESU_EFFECT_COMMITTED;expected_detail.scanned_uids=3;expected_detail.failed_uid=110499;
 expected_detail.revoke_attempted=true;expected_detail.revoke_status=-EINPROGRESS;expected_detail.revoke.inflight=2;
 expected_detail.refresh_attempted=true;expected_detail.refresh_status=-EPERM;
 expected_detail.publication.prepare_attempted=true;expected_detail.publication.prepare.status=-EPERM;
 CHECK(msu_management_runtime_uid_sync(&s,0,&out)==-EPERM);CHECK(calls==1);
 CHECK(out.result==3735928559ULL&&out.metadata_address==3735928559ULL&&out.metadata_length==MAPLESU_EFFECT_COMMITTED);
 expect("sync-detail");CHECK(strstr(logs,"scanned=3")&&strstr(logs,"failed_uid=110499"));
 reset();native_bad_receipt=1;expected_native.metadata_length=MAPLESU_EFFECT_COMMITTED;
 CHECK(msu_management_runtime_uid_sync(&s,0,&out)==-EIO);expect("sync-receipt");CHECK(strstr(logs,"native_error=0 native_status=0 metadata_version=1"));
 CHECK(out.metadata_length==MAPLESU_EFFECT_COMMITTED&&calls==1&&!allocation_live);
 reset();native_error=-EINPROGRESS;expected_native.result=19;expected_native.metadata_length=MAPLESU_EFFECT_COMMITTED|MAPLESU_EFFECT_PENDING;
 CHECK(msu_management_runtime_uid_sync(&s,110499,&out)==-EINPROGRESS);
 CHECK(out.result==19&&out.metadata_length==expected_native.metadata_length&&calls==1&&!allocation_live);
 reset();native_error=-EINTR;expected_native.result=23;expected_native.metadata_length=MAPLESU_EFFECT_COMMITTED;
 CHECK(msu_management_runtime_uid_sync(&s,110499,&out)==-EINTR);
 CHECK(out.result==23&&out.metadata_length==MAPLESU_EFFECT_COMMITTED&&calls==1&&!allocation_live);
 expect("sync-detail");
 reset();CHECK(msu_management_runtime_uid_sync(&s,0,&out)==0);CHECK(!logs[0]);
 reset();copy_from_error=1;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-EFAULT);expect("readback-descriptor");CHECK(!calls);
 reset();descriptor.reserved=1;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-EINVAL);expect("readback-shape");descriptor.reserved=0;
 reset();range_error=1;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-EINVAL);expect("readback-range");
 reset();acquire_error=-ESTALE;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-ESTALE);expect("readback-acquire");CHECK(!put_calls);
 reset();expected_native.metadata_version=1;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-EIO);expect("readback-receipt");CHECK(put_calls==1);CHECK(strstr(logs,"native_error=0 native_status=0 metadata_version=1"));
 reset();acquire_error=-ESTALE;expected_native.metadata_address=3735928559ULL;
 CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-EIO);expect("readback-receipt");CHECK(!put_calls);CHECK(strstr(logs,"native_error=-116 native_status=-116 metadata_version=0 address_present=1"));
 reset();stage_mode=1;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-EIO);expect("readback-metadata");
 reset();descriptor.expected_revision=8;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-ESTALE);expect("readback-revision");descriptor.expected_revision=0;
 reset();expected_metadata.count=5;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-ENOSPC);expect("readback-capacity");
 reset();allocation_error=1;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-ENOMEM);expect("readback-allocation");
 reset();expected_metadata.count=1;record_error=-ESTALE;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-ESTALE);expect("readback-record");
 reset();check_error=-ESTALE;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-ESTALE);expect("readback-session");
 reset();copy_to_error=1;CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==-EFAULT);expect("readback-delivery");
 reset();CHECK(msu_management_runtime_uid_readback(&s,&op,&out)==0);CHECK(out.result==9&&put_calls==1&&!logs[0]);
 CHECK(!allocation_live);
 printf("checks=%u failures=%u\n",checks,failures);return failures?1:0;
}
'''

FACTORY = r'''
struct msu_uid_snapshot {int unused;};
struct msu_uid_snapshot_metadata {u32 schema,count,record_bytes,reserved;u64 content_revision;maplesu_host_instance host;};
struct msu_su_runtime_readback {struct msu_uid_snapshot *snapshot;};
static struct {maplesu_host_instance host;u64 controller;void *provider;} runtime={{1,2},3,NULL};
static struct msu_uid_snapshot snapshot;
static int begin_error,observed_error,metadata_error,validate_error,missing_snapshot,invalid_metadata;
static unsigned drops,reads,validations,begins,observed_calls;
static u32 observed_effects;
static u64 observed_revision;
static bool context_sleepable;
static int view_begin(struct msu_su_runtime_readback*v,int(*f)(void*),void*c) {(void)v;(void)f;(void)c;++begins;return begin_error;}
static int view_validate(void *v) {(void)v;++validations;return validate_error;}
static void view_drop(struct msu_su_runtime_readback*v) {(void)v;++drops;}
static int msu_su_observed_sync(void*p,u32 u,int(*v)(void*),void*c,struct msu_su_observed_sync_receipt*d) {(void)p;(void)u;(void)v;(void)c;++observed_calls;d->effects=observed_effects;d->committed_revision=observed_revision;return observed_error;}
static struct msu_uid_snapshot *msu_uid_gateway_acquire(maplesu_host_instance*h,u64 c) {(void)h;(void)c;++reads;return missing_snapshot?NULL:&snapshot;}
static int msu_uid_snapshot_metadata(struct msu_uid_snapshot*s,struct msu_uid_snapshot_metadata*m) {(void)s;memset(m,0,sizeof(*m));m->schema=MAPLESU_UID_SNAPSHOT_SCHEMA;m->record_bytes=sizeof(maplesu_uid_record_v3);m->content_revision=7;m->host=runtime.host;if(invalid_metadata)m->record_bytes=0;return metadata_error;}
static void msu_uid_snapshot_put(struct msu_uid_snapshot*s) {(void)s;}
static bool host_equal(maplesu_host_instance*h) {return h->low==1&&h->high==2;}
static bool sleepable(void) {return context_sleepable;}
#define MSU_UID_SNAPSHOT_MAX_RECORDS MAPLESU_UID_SNAPSHOT_MAX_RECORDS
@@FUNCTIONS@@
static int validator(void *c) {(void)c;return 0;}
static void reset(void) {reset_allocations();memset(logs,0,sizeof(logs));begin_error=observed_error=metadata_error=validate_error=missing_snapshot=invalid_metadata=0;drops=reads=validations=begins=observed_calls=0;observed_effects=MAPLESU_EFFECT_COMMITTED;observed_revision=0;context_sleepable=true;}
int main(void) {
 maplesu_response_owner_v3 out;struct msu_su_observed_sync_receipt detail;
 struct msu_su_runtime_readback *view;maplesu_uid_metadata_v3 metadata;
 reset();memset(&detail,0xa5,sizeof(detail));struct msu_su_observed_sync_receipt original=detail;
 CHECK(msu_su_runtime_sync_held(0,NULL,validator,NULL,&detail)==-EINVAL);
 CHECK(!allocation_calls&&!begins&&!memcmp(&detail,&original,sizeof(detail)));
 reset();allocation_fail_at=1;context_sleepable=false;
 CHECK(msu_su_runtime_sync_held(110499,&out,NULL,NULL,&detail)==-EINVAL);
 CHECK(out.status==-EINVAL&&!allocation_calls&&!allocation_live&&!begins&&!observed_calls&&!drops);
 reset();allocation_fail_at=1;context_sleepable=false;
 CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,&detail)==-EWOULDBLOCK);
 CHECK(out.status==-EWOULDBLOCK&&!allocation_calls&&!allocation_live&&!begins&&!observed_calls&&!drops);
 reset();memset(&out,0xa5,sizeof(out));allocation_fail_at=1;
 memset(&original,0,sizeof(original));original.full_uid=110499;original.status=-ENOMEM;
 CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,&detail)==-ENOMEM);
 CHECK(out.status==-ENOMEM&&!out.result&&!out.metadata_length&&!out.metadata_address&&!out.metadata_version);
 CHECK(allocation_calls==1&&!allocation_live&&!begins&&!observed_calls&&!drops&&!memcmp(&detail,&original,sizeof(detail)));
 reset();allocation_fail_at=2;
 CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,NULL)==-ENOMEM);
 CHECK(out.status==-ENOMEM&&!out.result&&!out.metadata_length&&allocation_calls==2&&!allocation_live&&!begins&&!observed_calls&&!drops);
 reset();begin_error=-EPERM;CHECK(msu_su_runtime_sync_held(0,&out,validator,NULL,&detail)==-EPERM);expect("factory-sync-view");CHECK(!drops&&!reads);
 reset();begin_error=-EPERM;CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,NULL)==-EPERM);
 CHECK(out.status==-EPERM&&allocation_calls==2&&!allocation_live&&begins==1&&!observed_calls&&!drops);
 reset();begin_error=-EINTR;CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,&detail)==-EINTR);
 CHECK(out.status==-EINTR&&detail.status==-EINTR&&detail.full_uid==110499&&begins==1&&!observed_calls&&!drops&&!reads&&!allocation_live);
 reset();observed_error=-EPERM;CHECK(msu_su_runtime_sync_held(0,&out,validator,NULL,&detail)==-EPERM);expect("factory-sync-observed");CHECK(drops==1&&out.metadata_length==MAPLESU_EFFECT_COMMITTED);
 reset();observed_error=-EPERM;validate_error=-ESTALE;CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,&detail)==-EPERM);expect("factory-sync-observed");CHECK(strstr(logs,"post_error=-116")&&strstr(logs,"uid=110499"));CHECK(out.metadata_length==MAPLESU_EFFECT_COMMITTED);
 reset();missing_snapshot=1;CHECK(msu_su_runtime_sync_held(0,&out,validator,NULL,&detail)==-ESTALE);expect("factory-sync-snapshot");CHECK(drops==1&&reads==1);
 reset();invalid_metadata=1;CHECK(msu_su_runtime_sync_held(0,&out,validator,NULL,&detail)==-EUCLEAN);expect("factory-sync-snapshot");
 reset();validate_error=-ESTALE;CHECK(msu_su_runtime_sync_held(0,&out,validator,NULL,&detail)==-ESTALE);expect("factory-sync-post");
 reset();CHECK(msu_su_runtime_sync_held(0,&out,validator,NULL,&detail)==0);CHECK(out.result==7&&out.metadata_length==MAPLESU_EFFECT_COMMITTED&&!logs[0]);
 reset();CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,NULL)==0);
 CHECK(out.result==7&&out.metadata_length==MAPLESU_EFFECT_COMMITTED&&allocation_calls==2&&observed_calls==1&&drops==1&&!allocation_live&&!logs[0]);
 reset();observed_error=-EINPROGRESS;observed_effects=MAPLESU_EFFECT_COMMITTED|MAPLESU_EFFECT_PENDING;observed_revision=19;
 CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,NULL)==-EINPROGRESS);
 CHECK(out.status==-EINPROGRESS&&out.result==19&&out.metadata_length==observed_effects&&observed_calls==1&&drops==1&&!reads&&!allocation_live);
 reset();observed_revision=23;validate_error=-ESTALE;
 CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,&detail)==-ESTALE);
 CHECK(out.status==-ESTALE&&out.result==23&&out.metadata_length==MAPLESU_EFFECT_COMMITTED&&detail.committed_revision==23&&detail.status==-ESTALE&&drops==1&&!reads&&!allocation_live);
 reset();observed_error=-EINTR;validate_error=-ESTALE;observed_revision=29;
 CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,&detail)==-EINTR);
 CHECK(out.status==-EINTR&&out.result==29&&out.metadata_length==MAPLESU_EFFECT_COMMITTED&&detail.status==-EINTR&&detail.effects==MAPLESU_EFFECT_COMMITTED);
 CHECK(observed_calls==1&&validations==1&&drops==1&&!reads&&!allocation_live);expect("factory-sync-observed");
 reset();validate_error=-EINTR;observed_revision=31;
 CHECK(msu_su_runtime_sync_held(110499,&out,validator,NULL,NULL)==-EINTR);
 CHECK(out.status==-EINTR&&out.result==31&&out.metadata_length==MAPLESU_EFFECT_COMMITTED&&observed_calls==1&&validations==1&&drops==1&&!reads&&!allocation_live);
 expect("factory-sync-post");
 reset();begin_error=-EPERM;CHECK(msu_su_runtime_readback_acquire(validator,NULL,&view,&metadata,&out)==-EPERM);expect("factory-readback-view");
 reset();missing_snapshot=1;CHECK(msu_su_runtime_readback_acquire(validator,NULL,&view,&metadata,&out)==-ESTALE);expect("factory-readback-snapshot");
 reset();invalid_metadata=1;CHECK(msu_su_runtime_readback_acquire(validator,NULL,&view,&metadata,&out)==-EUCLEAN);expect("factory-readback-metadata");
 reset();validate_error=-ESTALE;CHECK(msu_su_runtime_readback_acquire(validator,NULL,&view,&metadata,&out)==-ESTALE);expect("factory-readback-validate");
 reset();CHECK(msu_su_runtime_readback_acquire(validator,NULL,&view,&metadata,&out)==0);CHECK(view&&out.result==7&&!logs[0]);kfree(view);
 CHECK(!allocation_live);
 printf("checks=%u failures=%u\n",checks,failures);return failures?1:0;
}
'''

RELOAD = r'''
#define MSU_SU_REGISTRY_MAX_UIDS 16U
struct msu_su_observed_provider {struct {void *owner;int(*list_uids)(void*,u32*,u32,u32*);}authority;};
static int list_error,track_error,allocation_error;static u32 list_count;static unsigned tracks;
static int list_uids(void*o,u32*u,u32 cap,u32*c) {(void)o;(void)cap;*c=list_count;u[0]=110499;return list_error;}
static void *kvcalloc(size_t n,size_t s,int f) {(void)f;return allocation_error?NULL:fixture_allocate(n*s,true);}
static void kvfree(void *p) {fixture_free(p);}
static int msu_observed_track(struct msu_su_observed_provider*p,u32 u) {(void)p;(void)u;++tracks;return track_error;}
@@FUNCTIONS@@
static void reset(void) {reset_allocations();memset(logs,0,sizeof(logs));list_error=track_error=allocation_error=0;list_count=1;tracks=0;}
int main(void) {
 struct msu_su_observed_provider provider={{NULL,list_uids}};
 reset();list_error=-EPERM;CHECK(msu_observed_reload(&provider)==-EPERM);expect("authority-list");CHECK(!tracks);
 reset();allocation_error=1;CHECK(msu_observed_reload(&provider)==-ENOMEM);expect("authority-allocation");
 reset();list_count=17;CHECK(msu_observed_reload(&provider)==-EOVERFLOW);expect("authority-count");CHECK(!tracks);
 reset();track_error=-ESTALE;CHECK(msu_observed_reload(&provider)==-ESTALE);expect("authority-track");CHECK(tracks==1);
 reset();list_error=-ENOENT;CHECK(msu_observed_reload(&provider)==0);CHECK(!tracks&&!logs[0]);
 reset();CHECK(msu_observed_reload(&provider)==0);CHECK(tracks==1&&!logs[0]);
 CHECK(!allocation_live);
 printf("checks=%u failures=%u\n",checks,failures);return failures?1:0;
}
'''

LEGACY = r'''
#define noinline __attribute__((noinline))
#define min(a,b) ((a)<(b)?(a):(b))
#define MSU_SU_INSTALL_MAX_MEMBERS 1024U
typedef int refcount_t;
struct file {int unused;};struct kstat {int unused;};
struct msu_su_install_member {char package[256];};
struct msu_su_verified_install {u32 full_uid,member_count;void *pin;struct msu_su_install_member *members;unsigned char installation_id[32];};
struct msu_su_saved_grant {u32 full_uid,decision;unsigned char installation_id[32];struct {bool use_default,allow_su;}profile;};
@@LEGACY_STRUCTS@@
static int modern_error,read_error,revalidate_error,absence_error,match_error;
static unsigned modern_calls,legacy_reads,revalidations,absence_checks,matches,document_refs;
static const char *legacy_text;
static size_t fixture_strnlen(const char *text,size_t size) {const char *end=memchr(text,0,size);return end?(size_t)(end-text):size;}
#define strnlen fixture_strnlen
static int msu_su_modern_authority_grant(const struct msu_su_verified_install *i,struct msu_su_saved_grant *g) {
 ++modern_calls;if(modern_error)return modern_error;memset(g,0,sizeof(*g));g->full_uid=i->full_uid;g->decision=1;return 0;
}
static int msu_durable_read(const char *path,struct msu_durable_document *d) {
 (void)path;++legacy_reads;if(read_error)return read_error;
 memset(d,0,sizeof(*d));d->bytes=(void*)legacy_text;d->length=strlen(legacy_text);++document_refs;return 0;
}
static void msu_durable_drop(struct msu_durable_document *d) {(void)d;CHECK(document_refs==1);--document_refs;}
static int msu_durable_revalidate(const char *path,const struct msu_durable_document *d) {(void)path;(void)d;++revalidations;return revalidate_error;}
static int msu_durable_modern_absent(void) {++absence_checks;return absence_error;}
static int msu_durable_match(const struct msu_durable_row *row,const struct msu_su_verified_install *i) {(void)row;(void)i;++matches;return match_error;}
@@FUNCTIONS@@
static void reset(void) {
 CHECK(!document_refs);reset_allocations();modern_error=-ENODATA;read_error=revalidate_error=absence_error=match_error=0;
 modern_calls=legacy_reads=revalidations=absence_checks=matches=0;legacy_text="fixture.target\n";
}
int main(void) {
 struct msu_durable_authority authority={0};struct msu_su_install_member member={"fixture.target"};
 struct msu_su_verified_install install={.full_uid=10499,.member_count=1,.pin=&authority,.members=&member,.installation_id={41}};
 struct msu_su_saved_grant grant,original;
 reset();modern_error=0;CHECK(msu_durable_grant(&authority,&install,&grant)==0);
 CHECK(grant.full_uid==10499&&grant.decision==1&&modern_calls==1&&!legacy_reads&&!revalidations&&!absence_checks);
 const int native_errors[]={-ENOENT,-ENOMEM,-EINTR,-ESTALE,-EBADMSG,-EAGAIN};
 for(unsigned i=0;i<sizeof(native_errors)/sizeof(native_errors[0]);++i) {
  reset();memset(&grant,0xa5,sizeof(grant));original=grant;modern_error=native_errors[i];
  CHECK(msu_durable_grant(&authority,&install,&grant)==native_errors[i]);
  CHECK(modern_calls==1&&!legacy_reads&&!memcmp(&grant,&original,sizeof(grant))&&!document_refs);
 }
 reset();CHECK(msu_durable_grant(&authority,&install,&grant)==0);
 CHECK(grant.full_uid==10499&&grant.decision==1&&grant.installation_id[0]==41&&grant.profile.use_default&&grant.profile.allow_su);
 CHECK(modern_calls==1&&legacy_reads==1&&revalidations==1&&absence_checks==1&&!matches&&!document_refs);
 reset();install.full_uid=110499;memset(&grant,0xa5,sizeof(grant));original=grant;
 CHECK(msu_durable_grant(&authority,&install,&grant)==-ENOENT);
 CHECK(!memcmp(&grant,&original,sizeof(grant))&&legacy_reads==1&&!revalidations&&!document_refs);install.full_uid=10499;
 reset();legacy_text="@maplesu_uid_v1:10499:0:0:0:fixture.target:\n";
 CHECK(msu_durable_grant(&authority,&install,&grant)==0);
 CHECK(grant.full_uid==10499&&!grant.decision&&!grant.profile.use_default&&!grant.profile.allow_su&&!matches&&!document_refs);
 reset();legacy_text="@maplesu_uid_v1:10499:1:1:2:fixture.target:fixture.target=1,2\n";
 CHECK(msu_durable_grant(&authority,&install,&grant)==0);CHECK(matches==1&&grant.decision==1&&!document_refs);
 reset();legacy_text="@maplesu_uid_v1:10499:1:1:2:fixture.target:fixture.target=1,2\n";match_error=-ESTALE;
 memset(&grant,0xa5,sizeof(grant));original=grant;CHECK(msu_durable_grant(&authority,&install,&grant)==-ESTALE);
 CHECK(matches==1&&!revalidations&&!memcmp(&grant,&original,sizeof(grant))&&!document_refs);
 reset();revalidate_error=-EINTR;memset(&grant,0xa5,sizeof(grant));original=grant;
 CHECK(msu_durable_grant(&authority,&install,&grant)==-EINTR);
 CHECK(revalidations==1&&!absence_checks&&!memcmp(&grant,&original,sizeof(grant))&&!document_refs);
 reset();absence_error=-EAGAIN;memset(&grant,0xa5,sizeof(grant));original=grant;
 CHECK(msu_durable_grant(&authority,&install,&grant)==-EAGAIN);
 CHECK(revalidations==1&&absence_checks==1&&!memcmp(&grant,&original,sizeof(grant))&&!document_refs);
 reset();read_error=-EIO;memset(&grant,0xa5,sizeof(grant));original=grant;
 CHECK(msu_durable_grant(&authority,&install,&grant)==-EIO);
 CHECK(legacy_reads==1&&!revalidations&&!memcmp(&grant,&original,sizeof(grant))&&!document_refs);
 reset();legacy_text="bad package\n";memset(&grant,0xa5,sizeof(grant));original=grant;
 CHECK(msu_durable_grant(&authority,&install,&grant)==-EBADMSG);
 CHECK(!revalidations&&!memcmp(&grant,&original,sizeof(grant))&&!document_refs);
 reset();CHECK(msu_durable_grant(NULL,&install,&grant)==-EINVAL);CHECK(!modern_calls&&!legacy_reads);
 printf("checks=%u failures=%u\n",checks,failures);return failures?1:0;
}
'''


RESIDENT = r'''
#define noinline __attribute__((noinline))
#define __user
static unsigned fence_calls,kernel_copies,user_copies;
static unsigned fail_fence;
static bool kernel_error,user_error;
static unsigned char input[MAPLESU_READ_MAX_BYTES],output[MAPLESU_READ_MAX_BYTES];
static bool msu_owner_snapshot(u32 uid,u32 epoch) {
 ++fence_calls;return uid==110499&&epoch==17&&fence_calls!=fail_fence;
}
static int copy_from_kernel_nofault(void *to,const void *from,size_t n) {
 ++kernel_copies;if(kernel_error)return -EFAULT;memcpy(to,from,n);return 0;
}
static int copy_to_user_nofault(void *to,const void *from,size_t n) {
 ++user_copies;if(user_error)return -EFAULT;memcpy(to,from,n);return 0;
}
@@FUNCTIONS@@
static void reset(void) {
 fence_calls=kernel_copies=user_copies=fail_fence=0;kernel_error=user_error=false;
 memset(output,0x5a,sizeof(output));for(size_t i=0;i<sizeof(input);++i)input[i]=(unsigned char)i;
}
int main(void) {
 maplesu_read_owner_v3 read={.destination_user=(uintptr_t)output,.length=24};
 maplesu_metadata_owner_v3 metadata;
 reset();CHECK(msu_owner_copy_read(110499,17,(uintptr_t)input,&read,NULL)==MAPLESU_REQUEST_STATUS_OK);
 CHECK(kernel_copies==1&&user_copies==1&&fence_calls==2&&!memcmp(output,input,read.length));
 memset(&metadata,0xa5,sizeof(metadata));read.length=sizeof(metadata);
 reset();CHECK(msu_owner_copy_read(110499,17,0,&read,&metadata)==MAPLESU_REQUEST_STATUS_OK);
 CHECK(!kernel_copies&&user_copies==1&&fence_calls==2&&!memcmp(output,&metadata,sizeof(metadata)));
 read.length=24;reset();kernel_error=true;
 CHECK(msu_owner_copy_read(110499,17,(uintptr_t)input,&read,NULL)==MAPLESU_REQUEST_STATUS_FAULT);
 CHECK(kernel_copies==1&&!fence_calls&&!user_copies&&output[0]==0x5a);
 reset();fail_fence=1;
 CHECK(msu_owner_copy_read(110499,17,(uintptr_t)input,&read,NULL)==MAPLESU_REQUEST_STATUS_INVALID);
 CHECK(fence_calls==1&&!user_copies&&output[0]==0x5a);
 reset();user_error=true;
 CHECK(msu_owner_copy_read(110499,17,(uintptr_t)input,&read,NULL)==MAPLESU_REQUEST_STATUS_FAULT);
 CHECK(fence_calls==1&&user_copies==1&&output[0]==0x5a);
 reset();fail_fence=2;
 CHECK(msu_owner_copy_read(110499,17,(uintptr_t)input,&read,NULL)==MAPLESU_REQUEST_STATUS_INVALID);
 CHECK(fence_calls==2&&user_copies==1&&!memcmp(output,input,read.length));
 printf("checks=%u failures=%u\n",checks,failures);return failures?1:0;
}
'''

CAPTURE = r'''
#define noinline __attribute__((noinline))
#define MSU_RECORD_PATH 128
#define MSU_SU_INSTALL_MAX_MEMBERS 2
typedef uint8_t u8;
struct file { unsigned refs; };
struct kstat { unsigned value; };
struct kref { unsigned refs; };
struct msu_record_bytes { const void *data; size_t length; };
struct msu_record_workspace { int value; };
struct msu_observed_identity_workspace { int value; };
struct msu_install_record { char apk_path[MSU_RECORD_PATH]; };
struct msu_su_install_member { char package[64]; };
struct msu_observed_record_identity { u8 value[4]; };
struct msu_observed_member {
 struct msu_su_install_member name;char apk_path[MSU_RECORD_PATH],code_path[MSU_RECORD_PATH];
 struct file *apk;struct kstat stat;struct msu_observed_record_identity identity;int identity_error;
};
struct msu_observed_pin {
 struct kref refs;u32 full_uid,count;u8 id[32];
 struct msu_su_install_member names[MSU_SU_INSTALL_MAX_MEMBERS];struct msu_observed_member members[2];
};
@@DOCUMENT@@
static struct file held_file;
static unsigned io_calls,fail_io;
static int step(void) {return ++io_calls==fail_io?-EINTR:0;}
static void *kvzalloc(size_t n,int flags) {(void)flags;return fixture_allocate(n,true);}
static void *kcalloc(size_t n,size_t s,int flags) {(void)flags;return fixture_allocate(n*s,true);}
static void kvfree(void *p) {fixture_free(p);}
static void kref_init(struct kref *p) {p->refs=1;}
static void fput(struct file *p) {CHECK(p==&held_file&&p->refs);--p->refs;}
static void *msu_dynamic_file_inode(struct file *p) {return p;}
static void msu_observed_put(struct msu_observed_pin *p) {
 for(u32 i=0;i<p->count;++i)if(p->members[i].apk)fput(p->members[i].apk);fixture_free(p);
}
static void msu_observed_drop_document(struct msu_observed_document *p) {
 if(p->file)fput(p->file);memset(p,0,sizeof(*p));
}
static int msu_observed_document(const char *const *paths,unsigned count,bool missing,struct msu_observed_document *out) {
 (void)count;(void)missing;int error=step();if(error)return error;
 out->file=&held_file;++held_file.refs;out->path=paths[0];return 0;
}
static int msu_kernel_stat_protected_path(const char *path,bool directory,struct file **out,struct kstat *stat) {
 (void)path;(void)directory;int error=step();*out=NULL;if(error)return error;
 *out=&held_file;++held_file.refs;memset(stat,0,sizeof(*stat));return 0;
}
static int msu_observed_members(const struct msu_observed_document *doc,u32 uid,struct msu_observed_pin *pin) {
 (void)doc;(void)uid;pin->count=1;strcpy(pin->members[0].name.package,"fixture.target");return 0;
}
static int msu_read_observed_install_records(struct msu_record_bytes a,struct msu_record_bytes b,
 struct msu_record_bytes c,u32 uid,const char *package,struct msu_record_workspace *workspace,struct msu_install_record *out) {
 (void)a;(void)b;(void)c;(void)uid;(void)package;(void)workspace;
 strcpy(out->apk_path,"/data/app/fixture/base.apk");return 0;
}
static int msu_observed_open_apk(const char *path,char *apk,struct file **out,struct kstat *stat) {
 int error=step();*out=NULL;if(error)return error;strcpy(apk,path);*out=&held_file;++held_file.refs;
 memset(stat,0,sizeof(*stat));return 0;
}
static int msu_observed_sha256(const void *bytes,size_t n,u8 digest[32]) {(void)bytes;(void)n;memset(digest,1,32);return 0;}
static int msu_read_observed_record_identity(struct msu_record_bytes a,struct msu_record_bytes b,u32 uid,
 const char *package,struct msu_observed_identity_workspace *workspace,
 int(*hash)(const void*,size_t,u8[32]),struct msu_observed_record_identity *out) {
 (void)a;(void)b;(void)uid;(void)package;(void)workspace;(void)hash;memset(out,1,sizeof(*out));return 0;
}
static bool msu_observed_stat_equal(const struct kstat *a,const struct kstat *b) {return !memcmp(a,b,sizeof(*a));}
static void get_random_bytes(void *bytes,size_t n) {memset(bytes,1,n);}
static const void *memchr_inv(const void *bytes,int value,size_t n) {
 const u8 *p=bytes;for(size_t i=0;i<n;++i)if(p[i]!=value)return p+i;return NULL;
}
@@FUNCTIONS@@
static void reset(void) {CHECK(!held_file.refs);reset_allocations();io_calls=fail_io=0;}
int main(void) {
 struct msu_observed_pin *out;
 for(unsigned fail=1;fail<=5;++fail) {
  reset();allocation_fail_at=fail;out=(void*)(uintptr_t)1;
  CHECK(msu_observed_capture(110499,&out)==-ENOMEM);
  CHECK(!out&&!allocation_live&&!held_file.refs&&!io_calls);
 }
 reset();CHECK(msu_observed_capture(110499,&out)==0);
 CHECK(out&&out->count==1&&out->full_uid==110499&&allocation_live==1&&held_file.refs==1);
 unsigned total_io=io_calls;msu_observed_put(out);CHECK(!allocation_live&&!held_file.refs);
 for(unsigned fail=1;fail<=total_io;++fail) {
  reset();fail_io=fail;out=(void*)(uintptr_t)1;
  CHECK(msu_observed_capture(110499,&out)==-EINTR);
  CHECK(!out&&!allocation_live&&!held_file.refs&&io_calls==fail);
 }
 reset();printf("checks=%u failures=%u\n",checks,failures);return failures?1:0;
}
'''


def function(text, name, optional=False):
    match = re.search(r'^(?:static\s+)?[^;\n]*\b' + re.escape(name) + r'\s*\([^;{]*\)\s*\{', text, re.M)
    if match is None:
        if optional:
            return ''
        raise ValueError('Function missing: ' + name)
    end = text.index('{', match.start()) + 1
    depth = 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[match.start():end]


def structure(text, name):
    return re.search(r'^struct ' + name + r'\s*\{.*?^\};', text, re.M | re.S).group()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--source-directory', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--cc', required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    native = args.root / 'runtime/ultra/identity/kernel'
    source = args.source_directory or native
    inputs = {p.name: p.read_bytes() for p in [source / n for n in
              ['manager_management.c', 'manager_su_runtime_factory.c', 'su_observed_install_source.c', 'su_durable_authority.c', 'manager_resident_host.c']]}
    header = (native / 'su_observed_install_source.h').read_text(encoding='utf-8')
    registry = (args.root / 'runtime/maplesu-sdk/sdk/src/module/su_redirect_tu/kernel/su_install_registry.h').read_text(encoding='utf-8')
    structs = '\n'.join([structure(registry, 'msu_su_revoke_receipt'),
                         structure(header, 'msu_su_observed_publication_receipt'),
                         structure(header, 'msu_su_observed_sync_receipt')])
    suites = [
        ('resident', 'manager_resident_host.c', RESIDENT, ['msu_owner_copy_read'], []),
        ('capture', 'su_observed_install_source.c', CAPTURE, ['msu_observed_capture'], []),
        ('management', 'manager_management.c', MANAGEMENT,
         ['msu_management_runtime_uid_sync', 'msu_management_runtime_uid_readback'], ['msu_management_uid_failure']),
        ('factory', 'manager_su_runtime_factory.c', FACTORY,
         ['msu_su_runtime_sync_held', 'msu_su_runtime_readback_acquire'], []),
        ('authority', 'su_observed_install_source.c', RELOAD,
         ['msu_observed_reload'], ['msu_observed_uid_error']),
        ('legacy', 'su_durable_authority.c', LEGACY,
         ['msu_durable_package', 'msu_durable_equal', 'msu_durable_uid', 'msu_durable_number',
          'msu_durable_split', 'msu_durable_member', 'msu_durable_parse', 'msu_durable_space',
          'msu_durable_line', 'msu_durable_legacy_grant', 'msu_durable_grant'], [])]
    results = []
    env = dict(os.environ)
    env['PATH'] = str(Path(args.cc).resolve().parent) + os.pathsep + env['PATH']
    for name, origin, template, required, optional in suites:
        text = inputs[origin].decode('utf-8')
        code = '\n'.join([function(text, n, True) for n in optional] + [function(text, n) for n in required])
        if name == 'capture':
            declaration = next(line for line in text.splitlines() if line.startswith('struct msu_observed_document {'))
            template = template.replace('@@DOCUMENT@@', declaration)
        if name == 'legacy':
            template = template.replace('@@LEGACY_STRUCTS@@', text[text.index('struct msu_durable_authority {'):
                text.index('static bool msu_durable_package(')])
        fixture = args.out / (name + '.c')
        fixture.write_text(COMMON.replace('@@STRUCTS@@', structs) + template.replace('@@FUNCTIONS@@', code), encoding='utf-8')
        output = args.out / (name + ('.exe' if os.name == 'nt' else ''))
        argv = [args.cc, '-std=c11', '-O0', '-Wall', '-Wextra', '-Werror', '-Wno-misleading-indentation',
                '-Wno-unused-variable', '-Wno-unused-function', '-I', str(args.root / 'runtime/ultra/authorization'),
                str(fixture), '-o', str(output)]
        compiled = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)
        (args.out / (name + '-compile.log')).write_text(compiled.stdout + compiled.stderr, encoding='utf-8')
        row = dict(suite=name, source=origin, command=argv, compileExit=compiled.returncode)
        if compiled.returncode == 0:
            run = subprocess.run([str(output)], env=env, capture_output=True, text=True, timeout=20)
            (args.out / (name + '-run.log')).write_text(run.stdout + run.stderr, encoding='utf-8')
            row.update(testExit=run.returncode, output=run.stdout + run.stderr)
        results.append(row)
    unchanged = all((source / n).read_bytes() == raw for n, raw in inputs.items())
    passed = unchanged and all(row['compileExit'] == 0 and row.get('testExit') == 0 for row in results)
    dependencies = [Path(__file__), native / 'su_observed_install_source.h',
                    args.root / 'runtime/maplesu-sdk/sdk/src/module/su_redirect_tu/kernel/su_install_registry.h',
                    args.root / 'runtime/ultra/authorization/request_protocol.h']
    receipt = dict(passed=passed, sources=[dict(path=str(source / n), sha256=hashlib.sha256(raw).hexdigest()) for n, raw in inputs.items()],
                   directTestDependencies=[dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest()) for path in dependencies],
                   sourceUnchanged=unchanged, results=results,
                   scope='Exact complete management sync/readback, factory sync/readback-acquire, authority reload, legacy parser and grant dispatch functions. Native session/view/provider/VFS, allocation, modern grant and legacy identity matcher are fixtures; dispatcher is not executed here. No field or device acceptance.')
    (args.out / 'RESULT.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, indent=2))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
