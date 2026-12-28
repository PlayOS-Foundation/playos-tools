# C++ Raylib starter template

PlayOS starter using **C++17** and the SDK raylib 6.0 framework + `libplayos`.
One source builds for device/emulator (musl) and desktop profiles. Use the C++
starter when you want modern C++ while staying on the supported Raylib/SDL3
SDK surface. C++ consumers of SDL3 can use `sdl3-game`'s C ABI through the same
headers (the S95 C++ header compatibility check covers all public headers).

See [docs/graphics.md](../../docs/graphics.md) for the capability matrix and
[docs/sdk.md](../../docs/sdk.md) for SDK layout and commands.

## Build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk

# Device (musl), default ES3 variant
$PLAYOS_SDK/scripts/build-device.sh . build-device

# Device GL 4.3 core variant
$PLAYOS_SDK/scripts/build-device.sh . build-gl43 -DPLAYOS_RAYLIB_VARIANT=gl43

# Desktop host window (SDK desktop libplayos shim + host raylib framework)
$PLAYOS_SDK/scripts/build-desktop.sh . build-desktop
```

Or with the unified PlayOS CLI:

```sh
"$PLAYOS_SDK/bin/playos" new cpp-game my-game
"$PLAYOS_SDK/bin/playos" build my-game --profile device
"$PLAYOS_SDK/bin/playos" build my-game --profile device --variant gl43
"$PLAYOS_SDK/bin/playos" build my-game --profile desktop
"$PLAYOS_SDK/bin/playos" run my-game --profile desktop
```

## Behaviour

Uses the public `libplayos` C ABI from C++ (`playos_lifecycle_poll`,
`playos_input_get_controller_state`) and Raylib for rendering: A toggles the
accent, B/TERMINATE/SIGTERM exit cleanly. Stage a device payload with `bin/game`,
`manifest.json`, and `assets/icon.png` under `/data/games/<id>/`.
