# SPDX-License-Identifier: GPL-3.0-or-later
"""Read Normal JNI identity from the current ioctl response on every call."""

SCAN_DRIVER_FD = r"""static inline int scan_driver_fd() {
    const char *kName = "[ksu_driver]";
    DIR *dir = opendir("/proc/self/fd");
    if (!dir) {
        return -1;
    }

    int found = -1;
    int scan_error = 0;
    struct dirent *de;
    char path[64];
    char target[PATH_MAX];

    for (;;) {
        errno = 0;
        de = readdir(dir);
        if (de == nullptr) {
            if (errno && !scan_error) scan_error = errno;
            break;
        }
        if (de->d_name[0] == '.') continue;
        char *endptr = nullptr;
        long fd_long = strtol(de->d_name, &endptr, 10);
        if (!de->d_name[0] || *endptr != '\0' || fd_long < 0 || fd_long > INT_MAX) continue;
        snprintf(path, sizeof(path), "/proc/self/fd/%s", de->d_name);
        ssize_t n = readlink(path, target, sizeof(target) - 1);
        if (n < 0) {
            // A descriptor can close during enumeration. Other read failures
            // leave the channel unresolved rather than proving its absence.
            if (errno != ENOENT && !scan_error) scan_error = errno ? errno : EIO;
            continue;
        }
        if (static_cast<size_t>(n) == sizeof(target) - 1) {
            if (!scan_error) scan_error = ENAMETOOLONG;
            continue;
        }
        target[n] = '\0';
        const char *base = strrchr(target, '/');
        base = base ? base + 1 : target;
        if (strstr(base, kName)) {
            found = static_cast<int>(fd_long);
            break;
        }
    }
    if (closedir(dir) != 0 && !scan_error) scan_error = errno ? errno : EIO;
    errno = found < 0 ? scan_error : 0;
    return found;
}
"""

CURRENT_INFO = """int get_current_info(struct ksu_get_info_cmd &info, bool fresh) {
    info = {};
    if (fresh && fd < 0) {
        errno = 0;
        fd = scan_driver_fd();
        if (fd < 0) return errno ? -errno : KSU_CURRENT_INFO_ABSENT;
    }
    if (ksuctl(KSU_IOCTL_GET_INFO, &info) == 0) {
        return 0;
    }
    // Only an unsupported ioctl selects the older ABI. Permission/transport
    // failures are current failures, and partial copy-out bytes grant nothing.
    int error = errno ? errno : EIO;
    if (error == ENOTTY) {
        info = {};
        if (ksuctl(KSU_IOCTL_GET_INFO_LEGACY, &info) == 0) {
            info.uapi_version = 0;
            return 0;
        }
        error = errno ? errno : EIO;
    }
    info = {};
    errno = error;
    return -error;
}

struct ksu_get_info_cmd get_info() {
    struct ksu_get_info_cmd info {};
    get_current_info(info, false);
    return info;
}

"""

CURRENT_INFO_JNI = """extern "C"
JNIEXPORT jintArray JNICALL
Java_dev_maplesu_manager_ksu_KsuNatives_getCurrentInfo(JNIEnv *env, jobject) {
    struct ksu_get_info_cmd info {};
    jint status = get_current_info(info, true);
    // Match the existing pre-driver getVersion()/is_manager() contract using
    // one current legacy reply, without adding a fallback to the old getters.
    if (status == KSU_CURRENT_INFO_ABSENT || status == -EBADF || status == -ENOTTY) {
        int32_t version = -1, flags = 0, result = 0;
        errno = 0;
        const int legacy_result = prctl(0xDEADBEEF, 2, &version, &flags, &result);
        const int legacy_error = errno;
        if (version > 0) {
            info.version = static_cast<uint32_t>(version);
            info.flags = static_cast<uint32_t>(flags) | KSU_GET_INFO_FLAG_MANAGER;
            status = 0;
        } else if (status == KSU_CURRENT_INFO_ABSENT && !(legacy_result == -1 && legacy_error == EINVAL &&
                   version == -1 && flags == 0 && result == 0)) {
            status = -(legacy_result < 0 ? (legacy_error ? legacy_error : EIO) : EPROTO);
        }
    }
    if (status < 0) errno = status == KSU_CURRENT_INFO_ABSENT ? ENODEV : -status;
    const jint values[] = {status, static_cast<jint>(info.version),
                           static_cast<jint>(info.flags), static_cast<jint>(info.uapi_version)};
    jintArray result = env->NewIntArray(4);
    if (result == nullptr) return nullptr;
    env->SetIntArrayRegion(result, 0, 4, values);
    return env->ExceptionCheck() ? nullptr : result;
}

"""


def patch_native_current_info(tree, _source):
    path = "manager/app/src/main/cpp/ksu.cc"
    text = tree.read(path)
    scan_start = text.index("static inline int scan_driver_fd() {")
    scan_end = text.index("\n}\n", scan_start) + 3
    tree.replace_once(path, text[scan_start:scan_end], SCAN_DRIVER_FD)
    text = tree.read(path)
    start = text.index("struct ksu_get_info_cmd get_info() {")
    end = text.index("uint32_t get_kernel_uapi_version()", start)
    tree.replace_once(path, text[start:end], CURRENT_INFO)
    tree.replace_once(path, "static struct ksu_get_info_cmd g_version {};\n\n", "")
    tree.replace_once(path,
        '        // 拿到 fd 说明现在能通了，把之前可能缓存的"不是管理器"结论作废\n'
        '        g_version = {};\n', "")
    tree.replace_once(path,
        "    /* get_info() 的结果被缓存在 g_version 里,切换隐身状态后必须让它\n"
        "     * 重新从内核读取 flags,否则 Natives.isManager 不会立刻变化。 */\n"
        "    g_version = {};\n", "")
    header = "manager/app/src/main/cpp/ksu.h"
    tree.replace_once(header, "uint32_t get_version();\n",
        "uint32_t get_version();\n\n"
        "// Outside the errno range: a complete driver scan found no channel.\n"
        "constexpr int KSU_CURRENT_INFO_ABSENT = -0x4B530001;\n\n"
        "// One current response: 0, explicit absence, or -errno with zeroed fields.\n"
        "int get_current_info(struct ksu_get_info_cmd &info, bool fresh = false);\n")
    jni = "manager/app/src/main/cpp/jni.cc"
    tree.replace_once(jni, "#include <cstring>\n", "#include <cstring>\n#include <cerrno>\n")
    tree.replace_once(jni, '#include "logging.h"\n\n', '#include "logging.h"\n\n' + CURRENT_INFO_JNI)
    text = tree.read(jni)
    start = text.index('extern "C"\nJNIEXPORT jobject JNICALL\nJava_dev_maplesu_manager_ksu_KsuNatives_getAppProfile(')
    end = text.index('\nextern "C"', start + 1)
    original = text[start:end]
    profile = original
    replacements = {
        "    bool useDefaultProfile = !keyOk || get_app_profile(&profile) != 0;\n":
            "    const int currentReadCode = keyOk ? get_app_profile(&profile) : -1;\n"
            "    const int currentReadErrno = !keyOk ? EINVAL : currentReadCode == 0 ? 0 : errno;\n"
            "    const bool useDefaultProfile = currentReadCode != 0;\n",
        '    auto currentUidField = env->GetFieldID(cls, "currentUid", "I");\n':
            '    auto currentUidField = env->GetFieldID(cls, "currentUid", "I");\n'
            '    auto currentReadCodeField = env->GetFieldID(cls, "currentReadCode", "I");\n'
            '    auto currentReadErrnoField = env->GetFieldID(cls, "currentReadErrno", "I");\n',
        "    if (jni_null(env, keyField) || jni_null(env, currentUidField) || jni_null(env, allowSuField) ||\n":
            "    if (jni_null(env, keyField) || jni_null(env, currentUidField) ||\n"
            "        jni_null(env, currentReadCodeField) || jni_null(env, currentReadErrnoField) || jni_null(env, allowSuField) ||\n",
        "    env->SetIntField(obj, currentUidField, profile.curr_uid);\n":
            "    env->SetIntField(obj, currentUidField, profile.curr_uid);\n"
            "    env->SetIntField(obj, currentReadCodeField, currentReadCode);\n"
            "    env->SetIntField(obj, currentReadErrnoField, currentReadErrno);\n",
    }
    for before, after in replacements.items():
        assert profile.count(before) == 1, before
        profile = profile.replace(before, after, 1)
    tree.replace_once(jni, original, profile)
    return [path, header, jni]


PATCHES_NATIVE_CURRENT_INFO = [{
    "name": "0028-native-current-info.patch",
    "summary": "Read current Normal identity and profile ioctl results without cached or default-profile success",
    "apply": patch_native_current_info,
    "status": "implemented",
}]
