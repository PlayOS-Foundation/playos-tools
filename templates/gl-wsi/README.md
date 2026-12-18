# GL WSI starter template

Minimal raw PlayOS game using `libplayos` + Wayland/EGL/OpenGL — no raylib. It
follows `playos-spec/src/game-window-contract.md` (fullscreen `xdg_toplevel`, configure-driven
size, lifecycle/input via libplayos, ALSA-free visual starter).

## Build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
$PLAYOS_SDK/scripts/build-device.sh . build-device                    # GLES3 (default)
$PLAYOS_SDK/scripts/build-device.sh . build-gl46 -DPLAYOS_GL_API=gl46 # desktop GL 4.6 core
$PLAYOS_SDK/scripts/build-desktop.sh . build-desktop                 # host window
```

Runtime shaders are in `resources/` (loaded relative to the game working directory). Stage a
device payload with `bin/game`, `manifest.json`, `assets/icon.png`, and `resources/` under
`/data/games/<id>/` (see `playos-refdistro/.kimi-code/skills/rogallydeveloper/SKILL.md`).

## Behaviour

Prints `WINDOW: API=GLES3|GL46 ...`; A toggles tint, B/TERMINATE/SIGTERM exit cleanly. The
device image provides GLES 3.2 and desktop GL 4.6 through EGL/GLVND; require no X11/GLX.
