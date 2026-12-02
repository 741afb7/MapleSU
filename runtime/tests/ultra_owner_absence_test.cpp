// Real production packet encoder and owner wire parser; only syscall/identity are seams.
#include "maplesu_request_private.h"
#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <limits>
#include <new>
#include <string>
#include <vector>
#include <unistd.h>

namespace fixture {
int checks=0, failures=0, dispatches=0, raw_errno=ENOENT, mutation=-1;
long raw_result=-1;
bool current=true, deadline=true, change_identity=false, complete=false, expire=false;
int32_t status=0;
void check(bool good,const char* label) { ++checks; if(!good) {++failures;std::fprintf(stderr,"FAIL %s errno=%d\n",label,errno);} }
long send(long number,...) {
    ++dispatches;
    va_list args; va_start(args,number); const auto* p=va_arg(args,const uint8_t*); va_end(args);
    constexpr size_t n=sizeof(MAPLESU_OWNER_ENVELOPE_PREFIX)-1;
    check(number==221 && !std::memcmp(p,MAPLESU_OWNER_ENVELOPE_PREFIX,n),"unchanged fixed envelope");
    std::array<uint8_t,18> frame{};
    for(size_t i=0;i<18;++i)frame[i]=p[n+i]+p[n+18+i];
    uint64_t pointer=0;std::memcpy(&pointer,frame.data()+10,8);
    const auto& req=*reinterpret_cast<const maplesu_request_owner_v3*>(pointer);
    auto* response=reinterpret_cast<maplesu_response_owner_v3*>(req.response_user);
    check(req.magic==MAPLESU_REQUEST_MAGIC && req.length==sizeof(req),"real request shape");
    if(complete) {
        response->completion_magic=MAPLESU_RESPONSE_MAGIC;
        response->version=MAPLESU_OWNER_PROTOCOL_VERSION; response->length=sizeof(*response);
        response->command=req.command; response->request_id=req.request_id; response->status=status;
    }
    if(mutation>=0) reinterpret_cast<uint8_t*>(response)[mutation]=0xa5;
    if(change_identity) current=false;
    if(expire) deadline=false;
    errno=raw_errno;return raw_result;
}
void reset() {dispatches=0;raw_errno=ENOENT;raw_result=-1;mutation=-1;current=deadline=true;change_identity=complete=expire=false;status=0;errno=0;}
}
namespace maplesu::deadline { bool available(){return fixture::deadline;} }
namespace kernel_module {
enum class KernelCmdFlag:uint8_t { SET_SUID_SGID=52 };
constexpr size_t kFrameSize=18,kMaskSize=18,kPacketTrailer=1,kRootKeyMaxLen=1024,kRootKeyMinLen=16;
constexpr long kKernelRequestSyscall=221;
std::atomic<uint64_t> request_sequence{0};
struct {RequestOwnerBinding binding{};} owner_channel,owner_management;
uint64_t maplesu_request_auth_state(){return 5;}
const char* current_module_root_key(){fixture::check(false,"legacy credential was not read");return nullptr;}
bool owner_identity_matches(const RequestOwnerBinding& binding){return fixture::current && binding.auth_state==5 && binding.process==uint64_t(getpid()) && binding.actual_uid==getuid();}
KModErr exchange_v2(uint32_t,uint64_t,uint64_t,bool,maplesu_response_owner_v3&,bool&,bool){fixture::check(false,"no legacy transport");return KModErr::ERR_MODULE_TEST_CHANNEL;}
#define syscall fixture::send
#include "production.inc"
#undef syscall
}
int main(){
    using namespace kernel_module;
    RequestOwnerBinding binding{};binding.auth_state=5;binding.process=getpid();binding.actual_uid=getuid();binding.full_uid=getuid();
    const auto call=[&](uint32_t command=MAPLESU_REQUEST_QUERY,uint64_t arg0=MAPLESU_OWNER_TASK_QUERY,uint64_t arg1=0,bool management=false){maplesu_response_owner_v3 response{};return owner_raw_exchange(command,arg0,arg1,binding,response,management);};
    fixture::reset();auto e=call();fixture::check(e==KModErr::ERR_MODULE_NO_BOOT && errno==ENOENT,"cold unhandled ENOENT is absent with original errno");fixture::check(fixture::dispatches==1,"absence queried exactly once");
    for(int no:{EACCES,EPERM,EINTR,EAGAIN,ENOSYS,EPROTO,ETIMEDOUT}) {fixture::reset();fixture::raw_errno=no;e=call();fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL && errno==EPROTO,"other syscall failures remain protocol unknown");}
    fixture::reset();fixture::raw_result=0;e=call();fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL,"stale errno on successful syscall is not absence");
    for(size_t i=0;i<sizeof(maplesu_response_owner_v3);++i){fixture::reset();fixture::mutation=i;e=call();fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL && errno==EPROTO,"every changed receipt byte prevents absence");}
    for(int status:{-EPERM,-ESTALE,-EINVAL}){fixture::reset();fixture::complete=true;fixture::status=status;e=call();fixture::check(e==(status==-EINVAL?KModErr::ERR_MODULE_PARAM:KModErr::ERR_MODULE_ROOT_KEY) && errno==-status,"complete native rejection retains status");}
    fixture::reset();fixture::complete=true;e=call();fixture::check(e==KModErr::OK,"complete success overrides unrelated syscall error");
    fixture::reset();fixture::current=false;e=call();fixture::check(e==KModErr::ERR_MODULE_ROOT_KEY && errno==ESTALE && fixture::dispatches==0,"stale initial identity never dispatches");
    fixture::reset();fixture::change_identity=true;e=call();fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL && errno==EPROTO,"identity change after syscall keeps the original uncertain error");
    fixture::reset();binding.epoch=7;e=call();fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL,"warm generation absence is unknown");binding.epoch=0;
    fixture::reset();e=call(MAPLESU_REQUEST_READ);fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL,"READ missing receipt stays unknown");
    fixture::reset();e=call(MAPLESU_REQUEST_SESSION_OPEN,0,0,true);fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL,"mutating session missing receipt stays unknown");
    fixture::reset();e=call(MAPLESU_REQUEST_QUERY,MAPLESU_OWNER_TASK_QUERY,1);fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL,"nonzero query payload is not discovery absence");
    fixture::reset();e=call(MAPLESU_REQUEST_QUERY,MAPLESU_OWNER_UID_QUERY);fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL,"negotiation query does not create absence");
    fixture::reset();fixture::deadline=false;e=call();fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL && fixture::dispatches==0,"deadline never becomes absence");
    fixture::reset();fixture::expire=true;e=call();fixture::check(e==KModErr::ERR_MODULE_TEST_CHANNEL && fixture::dispatches==1,"deadline expiring during syscall is not absence");
    std::printf("checks=%d failures=%d NO_BOOT=%lld\n",fixture::checks,fixture::failures,(long long)KModErr::ERR_MODULE_NO_BOOT);
    return fixture::failures?1:0;
}
