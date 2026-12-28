# Zig FFI starter template

Lightweight Zig skeleton using `@cImport` against the PlayOS `libplayos` and
SDL3 headers. **Zig is an external prerequisite**; the SDK does not bundle a Zig
toolchain. Device/desktop libraries come from the exported SDK.

See [docs/graphics.md](../../docs/graphics.md) and [docs/porting.md](../../docs/porting.md)
for the Raylib/SDL3 SDK surfaces and FFI rules.

## Prerequisites

- Zig 0.13+ (or a compatible release supporting `std.Build`)
- An exported PlayOS SDK (`PLAYOS_SDK`) with headers/libraries; host desktop
  shim/SDL3 framework for desktop builds.

## Check / build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk

# Device (musl) — set the target to musl and build against SDK device libs
PLAYOS_PROFILE=device zig build -Dtarget=x86_64-linux-musl -Doptimize=ReleaseSafe
cp zig-out/bin/game bin/game

# Desktop (SDK host shim + host SDL3 framework)
PLAYOS_PROFILE=desktop zig build -Doptimize=Debug
```

`sdk/scripts/check-ffi-starters.sh` runs `zig build` where Zig exists; otherwise
it reports an explicit `PARKED` result. The starter demonstrates the C ABI
import and `libplayos` calls; add SDL3/Raylib rendering calls as needed.
