/* SPDX-License-Identifier: MIT */
// C++11 public-header compatibility probe for the PlayOS SDK (Sprint 95).
// Compiles all public headers as C++ and links/checks the ABI version.
#include <playos/playos.h>
#include <playos/playos_account.h>
#include <playos/playos_audio.h>
#include <playos/playos_cloud.h>
#include <playos/playos_device.h>
#include <playos/playos_display.h>
#include <playos/playos_input.h>
#include <playos/playos_lifecycle.h>
#include <playos/playos_logging.h>
#include <playos/playos_power.h>
#include <playos/playos_storage.h>
#include <playos/playos_store.h>
#include <playos/playos_system.h>

static_assert(PLAYOS_API_VERSION == 1, "PlayOS C ABI major version changed");

int main()
{
    if (playos_system_api_version() != static_cast<uint32_t>(PLAYOS_API_VERSION))
        return 1;
    PlayOSControllerState pad = {};
    if (playos_input_controller_connected())
        (void)playos_input_get_controller_state(&pad);
    return 0;
}
