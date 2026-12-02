// Actual m023/m060 and fork transport; only the kernel reply and final environment are fixtures.
#include "../maplesu-sdk/sdk/src/kernel_request/module_base_kernel_request.cpp"
#include "../maplesu-sdk/sdk/src/maplesu_core/maplesu_root.cpp"
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
namespace fixture {
constexpr uint64_t descriptor=UINT64_C(0xffff000020000000);
constexpr maplesu_host_instance host{0x1122334455667788,0x8877665544332211};
struct Shared { unsigned parent_reads,child_queries,roots,closes,shells,forks; };
Shared* shared;pid_t parent;uint32_t uid=10498;bool armed=false,deny_child=false,missing_root=false;
unsigned checks=0,failures=0;
default_modules::module_root::RootTransitionResult transition;
void check(bool value,const char* label){++checks;if(!value){++failures;std::fprintf(stderr,"FAIL %s errno=%d\n",label,errno);}}
maplesu_metadata_owner_v3 metadata(){maplesu_metadata_owner_v3 v{};v.common.magic=MAPLESU_METADATA_MAGIC;v.common.version=MAPLESU_OWNER_METADATA_VERSION;v.common.length=sizeof(v);v.common.capabilities=MAPLESU_OWNER_CAPABILITIES|MAPLESU_CAP_APPEND64;v.common.kernel_base_displacement=-0x10000000;v.common.legacy_metadata_displacement=-0x1000;v.owner_schema=MAPLESU_OWNER_SCHEMA;v.owner_state=MAPLESU_OWNER_STATE_BOUND;v.owner_epoch=1;v.owner_full_uid=10498;v.host=host;return v;}
void reset(){using namespace kernel_module;armed=false;deny_child=false;missing_root=false;uid=10498;owner_management={};owner_channel={};helper_channel={};management_reply={};management_process=getpid();request_auth_state.store(1);transition={};std::memset(shared,0,sizeof(*shared));maplesu_request_set_operation_deadline_nanos(0);errno=0;}
void warm(){maplesu_metadata_owner_v3 m{};uint64_t address=0;kernel_module::RequestOwnerBinding b{};check(kernel_module::maplesu_request_owner_channel(m,address,b)==KModErr::OK,"warm real parent owner channel");std::memset(shared,0,sizeof(*shared));armed=true;}
}
namespace kernel_module {uint32_t get_page_size(){return 4096;}}
extern "C" uid_t __wrap_getuid(){return fixture::uid;}
extern "C" uid_t __wrap_geteuid(){return fixture::uid;}
extern "C" pid_t __real_fork();
extern "C" pid_t __wrap_fork(){++fixture::shared->forks;return __real_fork();}
extern "C" FILE* __real_popen(const char*,const char*);
extern "C" FILE* __wrap_popen(const char* cmd,const char* mode){++fixture::shared->shells;return __real_popen(cmd,mode);}
extern "C" long __wrap_syscall(long number,...){
 using namespace fixture;va_list args;va_start(args,number);const auto* packet=va_arg(args,const uint8_t*);va_end(args);
 constexpr size_t prefix=sizeof(MAPLESU_OWNER_ENVELOPE_PREFIX)-1;
 if(number!=221||std::memcmp(packet,MAPLESU_OWNER_ENVELOPE_PREFIX,prefix))std::abort();
 std::array<uint8_t,18> frame{};for(size_t i=0;i<frame.size();++i)frame[i]=packet[prefix+i]+packet[prefix+18+i];uint64_t ptr=0;std::memcpy(&ptr,frame.data()+10,sizeof(ptr));
 const auto& request=*reinterpret_cast<const maplesu_request_owner_v3*>(ptr);
 maplesu_response_owner_v3 reply{};reply.completion_magic=MAPLESU_RESPONSE_MAGIC;reply.version=MAPLESU_OWNER_PROTOCOL_VERSION;reply.length=sizeof(reply);reply.command=request.command;reply.request_id=request.request_id;
 const bool child=getpid()!=parent;
 if(request.command==MAPLESU_REQUEST_QUERY){if(child)++shared->child_queries;if(child&&deny_child)reply.status=-EPERM;else {reply.result=metadata().common.capabilities;reply.metadata_address=descriptor;reply.metadata_length=sizeof(maplesu_metadata_owner_v3);reply.metadata_version=MAPLESU_OWNER_METADATA_VERSION;}}
 else if(request.command==MAPLESU_REQUEST_READ){
  if(!child)++shared->parent_reads;
  if(!child&&armed)reply.status=-EINVAL;
  else {const auto& read=*reinterpret_cast<const maplesu_read_owner_v3*>(request.arg1);if(request.arg0!=descriptor||read.length!=sizeof(maplesu_metadata_owner_v3))std::abort();const auto value=metadata();std::memcpy(reinterpret_cast<void*>(read.destination_user),&value,sizeof(value));reply.result=sizeof(value);}
 }
 else if(request.command==MAPLESU_REQUEST_SESSION_OPEN){if(!child)std::abort();reply.result=0x91;}
 else if(request.command==MAPLESU_REQUEST_CRED_ROOT){if(!child)std::abort();++shared->roots;if(missing_root){errno=ENOENT;return -1;}uid=0;reply.metadata_length=MAPLESU_EFFECT_COMMITTED;}
 else if(request.command==MAPLESU_REQUEST_SESSION_CLOSE){if(!child)std::abort();++shared->closes;reply.metadata_length=MAPLESU_EFFECT_SESSION_CLOSED;}
 else std::abort();
 std::memcpy(reinterpret_cast<void*>(request.response_user),&reply,sizeof(reply));errno=ENOENT;return -1;
}
namespace default_modules::module_root {
KModErr set_current_root(bool){
 fixture::transition={};auto& v=fixture::transition;v.phase="credentials";v.owner_mode=v.credentials_managed=v.credentials_attempted=true;
 const auto e=kernel_module::maplesu_request_owner_root();v.error=v.credentials_error=e;v.system_error=is_failed(e)?errno:0;v.credentials=kernel_module::maplesu_request_management_reply();v.credentials_committed=v.credentials.completed&&(v.credentials.effects&MAPLESU_EFFECT_COMMITTED);return e;
}
RootTransitionResult current_root_transition(){return fixture::transition;}
}
extern "C" const char* __get_current_module_root_key_hd04aBTnbSZlTRP7S4mQpIeVvr2ssGjW(){std::abort();}
namespace kernel_module {KModErr maplesu_kernel_metadata_v2(maplesu_metadata_v2&,uint64_t&,bool&){std::abort();}KModErr maplesu_kernel_legacy_read(uint64_t,void*,uint32_t){std::abort();}}
int main(){using namespace fixture;parent=getpid();shared=static_cast<Shared*>(mmap(nullptr,sizeof(Shared),PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0));if(shared==MAP_FAILED)return 80;
 reset();warm();const auto auth=kernel_module::maplesu_request_auth_state();std::string output="untouched";const auto e=maplesu::sdk::run_root_cmd("printf '0\\n'",output);const auto r=maplesu::sdk::current_root_command_result();
 check(e==KModErr::OK&&output=="0\n","parent stale metadata cannot block fresh authenticated child Root");check(shared->parent_reads==0&&shared->child_queries==1,"one child discovery and zero parent metadata probes");check(shared->roots==1&&shared->closes==1&&shared->shells==1&&shared->forks==1,"single Root command and session close without replay");check(r.receipt_complete&&r.root_attempted&&r.root_returned&&r.error==KModErr::OK,"actual child root receipt reaches parent");check(kernel_module::maplesu_request_auth_state()==auth&&getuid()==10498,"parent identity and generation stay unchanged");
 reset();warm();deny_child=true;output="untouched";const auto denied=maplesu::sdk::run_root_cmd("printf 'unexpected'",output);const auto d=maplesu::sdk::current_root_command_result();check(denied==KModErr::ERR_MODULE_ROOT_KEY&&d.system_error==EPERM,"real child denial retains original code and errno");check(d.receipt_complete&&d.root_attempted&&d.root_returned&&shared->child_queries==1&&shared->roots==0&&shared->shells==0&&shared->forks==1,"denied child never starts the command or retries");check(output=="untouched","failed child does not replace output");
 reset();warm();missing_root=true;output="untouched";const auto missing=maplesu::sdk::run_root_cmd("printf 'unexpected'",output);const auto m=maplesu::sdk::current_root_command_result();check(missing==KModErr::ERR_MODULE_TEST_CHANNEL&&m.system_error==EPROTO,"unknown Root completion retains channel error");check(shared->roots==1&&shared->shells==0&&shared->forks==1,"unknown Root receipt never replays the operation");
 reset();output="untouched";check(maplesu::sdk::run_root_cmd(nullptr,output)==KModErr::ERR_MODULE_PARAM&&shared->forks==0,"null parameter stays local");check(maplesu::sdk::run_root_cmd("",output)==KModErr::ERR_MODULE_PARAM&&shared->forks==0,"empty parameter stays local");
 reset();timespec now{};clock_gettime(CLOCK_MONOTONIC,&now);const auto limit=int64_t(now.tv_sec)*1000000000+now.tv_nsec-1;maplesu_request_set_operation_deadline_nanos(limit);output="untouched";check(is_failed(maplesu::sdk::run_root_cmd("printf 'unexpected'",output))&&shared->forks==0&&shared->shells==0&&maplesu_request_operation_deadline_nanos()==limit,"original expired deadline never forks or starts shell");maplesu_request_set_operation_deadline_nanos(0);
 std::printf("actual m023/m060 parent cache checks=%u failures=%u\n",checks,failures);munmap(shared,sizeof(*shared));return failures?1:0;
}
