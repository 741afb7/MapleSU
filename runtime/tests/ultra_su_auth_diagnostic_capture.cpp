// Exercise the private inline TLS shared by production authorization TUs.
#include "src/module/su_redirect_tu/su_uid_write_result_private.h"

void capture_uid_runtime_sync_from_other_tu(KModErr error) {
    maplesu::su_auth::capture_uid_runtime_sync(error);
}
