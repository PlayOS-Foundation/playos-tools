# PlayOSUniverse cloud services in games (Sprint 112)

Last verified: 2026-12-28 (Sprint 112; current stack check) against `libplayos` 0.9.0 /
`PLAYOS_API_VERSION 1` and the S84 image stack. See [`cookbook.md`](cookbook.md) for
task recipes and [`api-reference.md`](api-reference.md) for the full `playos_cloud.h` table.

`libplayos` exposes leaderboards and achievements through `playos_cloud.h` (included by
`playos/playos.h`). Games never see tokens, credentials, refresh secrets, `/data/config`
or the cloud origin: the trusted `playos-account` daemon derives the title from the game
binding, issues short-lived service tickets and supplies the configured universe base URL.

## Manifest

Declare boards and trophies in `manifest.json`; the SDK validator
(`sdk/scripts/validate-manifest.py`) rejects malformed or duplicate definitions. IDs are
immutable slugs `[a-z0-9._-]{1,64}` (at most 32 boards, 128 achievements).

```json
{
  "leaderboards": [
    {
      "id": "high",
      "name": "High score",
      "description": "Best run score",
      "score_type": "integer",
      "order": "higher",
      "min": 0,
      "max": 1000000,
      "unit": "pts",
      "visibility": "public"
    }
  ],
  "achievements": [
    { "id": "first-run", "name": "First run", "description": "Finish a run", "points": 10 },
    { "id": "score-100", "name": "Century", "description": "Reach 100 points", "points": 25, "target": 100 }
  ]
}
```

Import the same definitions on the service side (`leaderboardd import-def
manifest.json`, `achievementd import-def manifest.json`).

## Game code

All calls are local-first: the game's `saves/.playos/cloud/{leaderboards,achievements}.json`
is updated atomically before any network request. Offline or unlinked play returns `0`
with `"offline":true`/pending flags so the game keeps working; the next online call syncs
the pending best score, unlocks and progress. Calls are bounded (write ≤ 2 s, read ≤ 5 s).

```c
#include <playos/playos.h>

if (playos_cloud_supported())
    printf("cloud transport available\n");

/* Higher score wins for "high" (order comes from the manifest). */
char *out = NULL;
size_t len = 0;
int rc = playos_leaderboard_submit("high", 1234.0, &out, &len);
if (rc == 0 && out) {
    fuse_console_write(out);   /* server JSON, or local offline JSON */
    free(out);
}

/* Top 10 plus my rank. */
out = NULL;
rc = playos_leaderboard_get("high", 10, 1, &out, &len);
free(out);

playos_achievement_progress("score-100", 100.0);
playos_achievement_unlock("first-run");
```

Return values are negative errno values (`-EINVAL` for invalid slugs/NaN scores, `-EACCES`
for rejected tickets, `-EAGAIN` for rate limits, `-ENOENT` for unknown definitions,
`-ENOTSUP` when no account transport exists). Missing manifest definitions do not prevent
local bests/unlocks from recording.

## Build and run the demo

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
"$PLAYOS_SDK/scripts/build-device.sh"   ../playos-samples/cloud-demo
"$PLAYOS_SDK/scripts/build-desktop.sh"  ../playos-samples/cloud-demo
"$PLAYOS_SDK/scripts/build-emulator.sh" ../playos-samples/cloud-demo
```

`playos-samples/cloud-demo` submits a score, reads the board, advances and unlocks an
achievement and prints the local/online JSON. On the desktop profile set
`XDG_DATA_HOME` and `PLAYOS_GAME_ID=com.example.cloud-demo`; on device the launcher sets
the game id and account binding.

## Trusted shell

The shell uses `playos_cloud_service_ticket(profile_id, service, title, ticket, n)` and
`playos_cloud_shell_get(profile_id, service, title, path, &json, &len)` over the
peer-checked `/run/playos/account.sock`; `ServiceTicket` requires gid/root trust and
returns the same short-lived ticket plus `base_url`. Games cannot call these.
