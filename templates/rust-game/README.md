# Rust FFI starter template

Lightweight Rust skeleton for PlayOS (`libplayos` + SDL3 C ABI) with the same
game layout/manifest as the C/C++ templates. **Rust/Cargo are external
prerequisites**; the SDK does not bundle a Rust runtime or board support package.

See [docs/graphics.md](../../docs/graphics.md) and [docs/porting.md](../../docs/porting.md)
for the Raylib/SDL3 SDK surfaces and FFI rules.

## Prerequisites

- Rust toolchain with the `x86_64-unknown-linux-musl` target for device builds:
  `rustup target add x86_64-unknown-linux-musl`
- An exported PlayOS SDK (`PLAYOS_SDK`) with headers/libraries, plus the host
  desktop shim/SDL3 desktop framework for desktop checks.

## Check / build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk

# Type/ABI check (no final link needed; build.rs configures SDK link paths)
cargo check --offline --manifest-path templates/rust-game/Cargo.toml

# Device build (musl) — cross-link against the SDK musl libs
PLAYOS_PROFILE=device cargo build --release --target x86_64-unknown-linux-musl \
  --manifest-path templates/rust-game/Cargo.toml
cp target/x86_64-unknown-linux-musl/release/game bin/game

# Desktop check/build against the SDK host shim + host SDL3 framework
PLAYOS_PROFILE=desktop cargo build --release \
  --manifest-path templates/rust-game/Cargo.toml
```

`cargo check` is run by `sdk/scripts/check-ffi-starters.sh` where Cargo exists;
otherwise the script reports an explicit `PARKED` result. A real rendering game
should link the SDL3/Raylib APIs it needs (the starter demonstrates `libplayos`
and `SDL_GetVersion`) and call `libplayos` lifecycle/storage APIs.
