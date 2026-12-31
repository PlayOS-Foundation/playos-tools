# PlayOSUniverse cloud services in games (Sprint 112 + Sprint 127)

Last verified: 2026-12-31 (current stack check) against `libplayos` 0.12.0 /
`PLAYOS_API_VERSION 1` and the S84 image stack. See [`cookbook.md`](cookbook.md) for
task recipes and [`api-reference.md`](api-reference.md) for the full `playos_cloud.h` table.

`libplayos` exposes leaderboards, achievements and versioned cloud saves through
`playos_cloud.h` (included by `playos/playos.h`). Games never see tokens, credentials, refresh secrets, `/data/config`
or the cloud origin: the trusted `playos-account` daemon derives the title from the game
binding, issues short-lived service tickets and supplies the configured universe base URL.

## Manifest

Declare boards and trophies in `manifest.json`; the SDK validator
(`sdk/scripts/validate-manifest.py`) rejects malformed or duplicate definitions. IDs are
immutable slugs `[a-z0-9._-]{1,64}` (at most 32 boards, 128 achievements). Required per
item: `min` and `max` on every leaderboard, `points` and `target` on every achievement.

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
    { "id": "first-run", "name": "First run", "description": "Finish a run", "points": 10, "target": 1 },
    { "id": "score-100", "name": "Century", "description": "Reach 100 points", "points": 25, "target": 100 }
  ]
}
```

Definitions are provisioned on the server from the published manifest: after publishing,
the operator runs the catalog reconcile (`./scripts/sync-cloud-defs.sh` in the identity
stack) or imports one manifest by hand with
`leaderboardd import-def --tenant playos --title <game-id> --manifest <file>` (same for
`achievementd`; the file must be mounted into the container). Until the definitions are
imported, submissions return 404 `unknown_title` and every call falls back offline. The
server defaults an omitted `points` to 0 and `target` to 1 for older published
manifests; leaderboards have no bounds default.

## Game code

All calls are local-first: the game's `saves/.playos/cloud/{leaderboards,achievements}.json`
is updated atomically before any network request. Offline or unlinked play returns `0`
with `"offline":true`/pending flags so the game keeps working; the next online call syncs
the pending best score, unlocks and progress. Calls are bounded (write ≤ 10 s, read ≤ 10 s).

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

## Cloud saves (Sprint 127)

`playos_cloud.h` adds slot-oriented save slots (`playos_cloud_save_list/upload/download/delete/sync`)
backed by the `saves` service (`aud=saves`, `/api/v1/saves/{title}[/{slot}]`). The slot
name and prefix match `^[a-z0-9][a-z0-9._-]{0,63}$`; payloads are opaque bytes up to
`PLAYOS_CLOUD_SAVE_MAX_BYTES` (4 MiB), with at most `PLAYOS_CLOUD_SAVE_MAX_SLOTS` (32)
slots per game/profile. No manifest field is required.

```c
#include <playos/playos.h>

char *out = NULL;
size_t len = 0;
int rc = playos_cloud_save_upload("autosave", data, data_len, &out, &len);
if (rc == 0 && out) {
    fuse_console_write(out);   /* {"status":"synced"|"queued",...} */
    free(out);
} else if (rc == -EEXIST) {
    /* base_version conflict: local payload preserved; inspect out, download to merge. */
    free(out);
}
out = NULL;
if (playos_cloud_save_download("autosave", &out, &len) == 0) {
    /* metadata + payload_base64 (+ previous_local_base64 when local_preserved) */
    free(out);
}
out = NULL;
playos_cloud_save_list("auto", &out, &len);   /* server merged with local flags */
free(out);
playos_cloud_save_sync(&out, &len);           /* flush queued uploads/tombstones */
free(out);
playos_cloud_save_delete("autosave");         /* 0 queued/deleted, -EEXIST conflict */
```

Local-first state lives under `<saves_path>/.playos/cloud/saves/` (`index.json`,
`<slot>.bin`, `conflicts/<slot>.local.bin`, tombstones in `index.json`). Upload/list/
delete/sync return `0` with `"offline":true`/`"pending":true` when offline or unlinked;
download falls back to the local copy (`0` + `"offline":true`) or `-ENOENT`. A stale
`base_version` returns `-EEXIST` and never overwrites the server slot; the local payload
is preserved and the next upload after acknowledgement (or a download+merge) resolves it.
Server-side storage is quota-bounded per `(tenant, title, account, slot)`; on-device the
service is reached through the same daemon ticket/base_url transport as leaderboards.

## Trusted shell

The shell uses `playos_cloud_service_ticket(profile_id, service, title, ticket, n)` and
`playos_cloud_shell_get(profile_id, service, title, path, &json, &len)` over the
peer-checked `/run/playos/account.sock`; `ServiceTicket` requires gid/root trust and
returns the same short-lived ticket plus `base_url`. Games cannot call these.
