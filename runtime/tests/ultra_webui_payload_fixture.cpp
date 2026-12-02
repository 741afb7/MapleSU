#include "../maplesu-sdk/sdk/src/payload/webui_loader/src/webroot_server.h"
#include "maplesu_request_private.h"
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unistd.h>

// Host-only boundary: production root-grant still issues the actual SDK call.
// The fixture records each issue and supplies a wire record or original failure.
namespace kernel_module {
KModErr maplesu_request_owner_legacy_module_credential(
        maplesu_legacy_module_credential_v3& output) {
    const char* descriptor = std::getenv("MAPLESU_TEST_LEGACY_ISSUE_FD");
    assert(descriptor);
    const char issued = 'I';
    assert(::write(std::atoi(descriptor), &issued, 1) == 1);
    const char* error = std::getenv("MAPLESU_TEST_LEGACY_ISSUE_ERROR");
    const char* system_error = std::getenv("MAPLESU_TEST_LEGACY_ISSUE_ERRNO");
    assert(error && system_error);
    const auto result = static_cast<KModErr>(std::strtoll(error, nullptr, 10));
    if (is_failed(result)) {
        errno = std::atoi(system_error);
        return result;
    }
    maplesu_legacy_module_credential_v3 candidate{};
    candidate.schema = MAPLESU_LEGACY_MODULE_CREDENTIAL_SCHEMA;
    candidate.bytes = sizeof(candidate);
    std::memset(candidate.credential, 'K', MAPLESU_LEGACY_MODULE_KEY_BYTES);
    output = candidate;
    return result;
}
}

namespace maplesu::payload::webui {
WebRootServer::~WebRootServer() = default;
bool WebRootServer::start(const ServerConfig&) {
    std::puts("STATIC_FALLBACK_CALLED");
    return false;
}
void WebRootServer::stop() {}
void wait_for_owner_exit(int) {}
}
