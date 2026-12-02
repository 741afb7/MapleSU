"""Exercise exact Normal scanner/current-info/JNI functions with controlled OS replies."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]

def function(text, signature):
    start = text.index(signature)
    pos = text.index("{", start)
    depth, end = 1, pos + 1
    while depth:
        depth += (text[end] == "{") - (text[end] == "}")
        end += 1
    return text[start:end]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cpp", type=Path, default=ROOT / "third_party/kernelsu/applied/manager/app/src/main/cpp")
    parser.add_argument("--cxx", default=r"C:\msys64\ucrt64\bin\g++.exe")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    cpp = args.cpp.resolve()
    inputs = [cpp / name for name in ["ksu.cc", "ksu.h", "jni.cc"]]
    before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    source, header, jni = [p.read_text(encoding="utf-8") for p in inputs]
    absent_status = next((line for line in header.splitlines() if line.startswith("constexpr int KSU_CURRENT_INFO_ABSENT = ")),
                         "constexpr int KSU_CURRENT_INFO_ABSENT = -0x4B530001;")
    harness = r"""
#include <cstdint>
#include <cstddef>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <climits>
#include <utility>
using ssize_t = std::ptrdiff_t;
struct DIR {};
struct dirent { char d_name[32]; };
static int fd = -1, scan_error, entry_error, end_error, legacy_error = EINVAL;
static int legacy_rc = -1, legacy_version = -1, legacy_flags, legacy_result;
static int reads, ioctls, prctls, failures;
static bool has_driver;
static DIR directory;
static dirent entry {"3"};
static DIR *opendir(const char *) { reads = 0; if (scan_error) { errno=scan_error; return nullptr; } return &directory; }
static dirent *readdir(DIR *) { if (reads++ == 0) return &entry; errno=end_error; return nullptr; }
static ssize_t readlink(const char *, char *target, size_t) {
    if (entry_error) { errno=entry_error; return -1; }
    const char *value=has_driver ? "anon_inode:[ksu_driver]" : "/dev/null";
    std::memcpy(target,value,std::strlen(value)); return std::strlen(value);
}
static int closedir(DIR *) { return 0; }
static int prctl(int, int, int32_t *version, int32_t *flags, int32_t *result) {
    ++prctls; *version=legacy_version; *flags=legacy_flags; *result=legacy_result;
    errno=legacy_error; return legacy_rc;
}
struct ksu_get_info_cmd { uint32_t version, flags, features, uapi_version; };
static constexpr uint32_t KSU_GET_INFO_FLAG_MANAGER=2, KSU_GET_INFO_FLAG_LKM=1;
ABSENT_STATUS
static constexpr unsigned long KSU_IOCTL_GET_INFO=2, KSU_IOCTL_GET_INFO_LEGACY=3;
static int ioctl_error = ENOTTY;
static int ksuctl(unsigned long, ksu_get_info_cmd *info) {
    ++ioctls; *info={}; errno=fd<0 ? EBADF : ioctl_error; return -1;
}
SCAN
CURRENT
LEGACY
using jint=int32_t;
struct Array { jint values[4]; };
using jintArray=Array *;
using jobject=void *;
#define JNIEXPORT
#define JNICALL
struct JNIEnv {
    Array result{};
    jintArray NewIntArray(int) { return &result; }
    void SetIntArrayRegion(jintArray a,int start,int count,const jint *v) { std::memcpy(a->values+start,v,count*sizeof(jint)); }
    bool ExceptionCheck() { return false; }
};
JNI
static JNIEnv env;
static void reset() {
    fd=-1; scan_error=entry_error=end_error=legacy_flags=legacy_result=0;
    legacy_error=EINVAL; legacy_rc=-1; legacy_version=-1; ioctls=prctls=0; has_driver=false; ioctl_error=ENOTTY;
}
static void expect(bool value,const char *name) {
    std::printf("%s %s\n",value?"PASS":"FAIL",name); if(!value) ++failures;
}
static bool snapshot(int status,int version=0,int flags=0,int uapi=0) {
    auto a=Java_dev_maplesu_manager_ksu_KsuNatives_getCurrentInfo(&env,nullptr);
    return a && a->values[0]==status && a->values[1]==version && a->values[2]==flags && a->values[3]==uapi;
}
int main() {
    reset(); expect(snapshot(KSU_CURRENT_INFO_ABSENT),"complete empty driver and unsupported legacy query are explicitly absent");
    expect(ioctls==0 && prctls==1,"absence uses one read-only scan and one legacy query without invalid ioctl");
    reset(); entry_error=ENOENT; expect(snapshot(KSU_CURRENT_INFO_ABSENT),"closed descriptor during scan is skipped like existing discovery");
    reset(); scan_error=ENODEV; expect(snapshot(-ENODEV) && prctls==0,"directory ENODEV is a real scan failure rather than absence");
    reset(); entry_error=ENODEV; expect(snapshot(-ENODEV) && prctls==0,"descriptor ENODEV is a real link failure rather than absence");
    reset(); end_error=ENODEV; expect(snapshot(-ENODEV) && prctls==0,"enumeration ENODEV is a real scan failure rather than absence");
    reset(); has_driver=true; ioctl_error=ENODEV; expect(snapshot(-ENODEV) && prctls==0,"existing driver ENODEV retains native errno without legacy fallback");
    reset(); legacy_error=ENODEV; expect(snapshot(-ENODEV),"legacy ENODEV retains errno distinct from explicit absence status");
    reset(); scan_error=EACCES; expect(snapshot(-EACCES) && prctls==0,"directory denial retains errno and never proves absence");
    reset(); entry_error=EPERM; expect(snapshot(-EPERM) && prctls==0,"descriptor link denial retains errno and never proves absence");
    reset(); end_error=EIO; expect(snapshot(-EIO) && prctls==0,"incomplete directory enumeration retains errno");
    reset(); legacy_error=EACCES; expect(snapshot(-EACCES),"legacy permission denial never proves absence");
    reset(); legacy_error=EINTR; expect(snapshot(-EINTR),"legacy interruption never proves absence");
    reset(); legacy_rc=0; legacy_error=0; expect(snapshot(-EPROTO),"unmodified successful legacy reply is malformed rather than absent");
    reset(); legacy_flags=1; expect(snapshot(-EINVAL),"partially changed legacy reply never proves absence");
    reset(); legacy_version=12345; legacy_flags=1; expect(snapshot(0,12345,3),"pre-driver legacy positive retains manager compatibility");
    reset(); has_driver=true; expect(snapshot(-ENOTTY),"existing driver with unsupported ioctls stays unknown");
    reset(); has_driver=true; ioctl_error=EACCES; expect(snapshot(-EACCES) && prctls==0,"driver permission failure has no fallback");
    reset(); fd=9; ioctl_error=EBADF; expect(snapshot(-EBADF),"stale known descriptor does not become a new absence proof");
    return failures ? 1 : 0;
}
"""
    values={"ABSENT_STATUS": absent_status,
            "SCAN":function(source,"static inline int scan_driver_fd()"),
            "CURRENT":function(source,"int get_current_info("),
            "LEGACY":function(header,"inline std::pair<int, int> legacy_get_info()"),
            "JNI":function(jni,'JNIEXPORT jintArray JNICALL\nJava_dev_maplesu_manager_ksu_KsuNatives_getCurrentInfo(')}
    for key,value in values.items(): harness=harness.replace("\n"+key+"\n","\n"+value+"\n")
    code=out/"normal-absence.cpp"
    code.write_text(harness,encoding="utf-8",newline="\n")
    exe=out/"normal-absence.exe"
    env=os.environ.copy(); env["PATH"]=str(Path(args.cxx).parent)+os.pathsep+env["PATH"]
    command=[args.cxx,"-std=c++17","-Wall","-Wextra","-Werror",str(code),"-o",str(exe)]
    compiled=subprocess.run(command,capture_output=True,text=True,env=env,timeout=45)
    (out/"compile.log").write_text(compiled.stdout+compiled.stderr,encoding="utf-8")
    result=compiled
    if result.returncode==0:
        result=subprocess.run([str(exe)],capture_output=True,text=True,env=env,timeout=10)
        (out/"tests.log").write_text(result.stdout+result.stderr,encoding="utf-8")
    after={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    row={"passed":result.returncode==0 and before==after,"returncode":result.returncode,"inputsUnchanged":before==after,"inputs":before,"compileCommand":command,"deviceAccess":False,"boundary":"Exact production scanner/current-info/JNI functions; controlled OS calls; no Android device claim"}
    (out/"RESULT.json").write_text(json.dumps(row,indent=2)+"\n",encoding="utf-8")
    print(result.stdout+result.stderr,end="")
    raise SystemExit(result.returncode if before==after else 1)

if __name__=="__main__": main()
