# Continuous integration for PlayOS SDK games

This guide shows a portable GitHub Actions workflow using the **published standalone SDK
bundle** and the existing `playos` CLI. It requires no PlayOS workspace, Buildroot
checkout, secrets or hardware. The workflow validates, builds (device/desktop), runs the
SDK's unit/doc checks and packages/verifies a `.gpk`. Device/emulator jobs are optional
and belong on a self-hosted/dev runner.

> Executable `playos ci init` workflow generation and the full game-contract test kit are
> planned for Sprint 122; until then copy the workflow below and adjust the SDK/version
> download source.

## Workflow example

Replace `<version>` with the SDK/image version you target (for example `0.3.51`). Assets
are attached to GitHub releases by `playos-refdistro` release/dev-release workflows; use
the matching `playos-sdk-<version>-linux-x86_64.tar.xz` and `.sha256` files.

```yaml
name: playos-ci

on:
  push:
  pull_request:

jobs:
  build-and-package:
    runs-on: ubuntu-24.04
    env:
      SDK_VERSION: "0.3.51"
    steps:
      - uses: actions/checkout@v4

      - name: Install Linux host prerequisites
        run: |
          sudo apt-get update
          sudo apt-get install -y --no-install-recommends \
            build-essential pkg-config cmake meson ninja-build \
            libwayland-dev wayland-protocols libwayland-bin \
            libasound2-dev libegl1-mesa-dev libgles2-mesa-dev \
            libgl1-mesa-dev libvulkan-dev glslang-tools \
            libdecor-0-dev libxkbcommon-dev xvfb

      - name: Download and verify standalone SDK
        env:
          GH_TOKEN: ${{ github.token }}
        run: |
          set -euo pipefail
          base="https://github.com/PlayOS-Foundation/playos-refdistro/releases/download"
          # Use the tag that carries the SDK bundle for your version:
          #   dev-v<version> for dev channel or v<version> for production.
          tag="dev-v${SDK_VERSION}"
          curl -fL -o "playos-sdk-${SDK_VERSION}-linux-x86_64.tar.xz" \
            "$base/$tag/playos-sdk-${SDK_VERSION}-linux-x86_64.tar.xz"
          curl -fL -o "playos-sdk-${SDK_VERSION}-linux-x86_64.tar.xz.sha256" \
            "$base/$tag/playos-sdk-${SDK_VERSION}-linux-x86_64.tar.xz.sha256"
          sha256sum -c "playos-sdk-${SDK_VERSION}-linux-x86_64.tar.xz.sha256"
          tar -xf "playos-sdk-${SDK_VERSION}-linux-x86_64.tar.xz"
          echo "PLAYOS_SDK=$PWD/playos-sdk-${SDK_VERSION}-linux-x86_64/sdk" >> "$GITHUB_ENV"
          echo "PATH=$PWD/playos-sdk-${SDK_VERSION}-linux-x86_64/sdk/bin:$PATH" >> "$GITHUB_ENV"

      - name: Verify SDK and project
        run: |
          set -euo pipefail
          playos doctor --json
          playos sdk info --json
          playos validate --json
          playos test . --json

      - name: Build device and desktop artifacts explicitly
        run: |
          set -euo pipefail
          playos build . --profile device --json
          playos build . --profile desktop --json

      - name: Package and verify .gpk
        run: |
          set -euo pipefail
          # Use the repository's development signing key or a CI secret path via
          # PLAYOS_DEV_KEY / --key; never commit a production signing key.
          playos pkg package . dist/game.gpk --key "$HOME/.playos/dev-key.sec" --json
          playos pkg verify dist/game.gpk --json
          playos pkg inspect dist/game.gpk --files

      - name: Upload package artifact
        uses: actions/upload-artifact@v4
        with:
          name: playos-gpk
          path: dist/game.gpk
```

Notes:

- `playos pkg package` prefers `--key <seed-file>` or `PLAYOS_DEV_KEY`. If neither is set
  the CLI creates a local `~/.playos/dev-key.sec` on first use (dev-only). For a stable CI
  identity, provide a dedicated development key via a repository/CI secret and never
  commit it.
- `playos test . --json` runs manifest validation and the supported device/desktop builds;
  see [`sdk.md`](sdk.md) for exit codes (`0` success, `1` validation/build failure, `2`
  usage/unsupported).
- `--profile desktop` needs a display only for **running**; compile builds work headless
  in CI. If you run a desktop smoke, wrap it with `xvfb-run -a` and a timeout.
- Emulator/device jobs need extra resources (emulator image or a dev Ally with
  `playos-devd`). Keep them in a separate manually dispatched job and never put device
  SSH keys/tokens in PR workflows. Document expected parked checks instead of faking them.
- `sdl3-game` (Meson) supports `device`/`emulator` builds, not `desktop`; omit the desktop
  build for that template.

## Hosted publishing (optional release job)

Publishing to the PlayOS Store is a separate explicitly authorized step, not part of PR
CI. Use a repository secret for the publisher token and verify the package first:

```yaml
      # Only on a protected release branch/tag, with an explicit environment approval.
      - name: Publish to PlayOS Store
        if: startsWith(github.ref, 'refs/tags/v')
        env:
          PLAYOS_MARKETPLACE_TOKEN: ${{ secrets.PLAYOS_MARKETPLACE_TOKEN }}
        run: |
          playos publish --store https://store.playos.dev \
            --token "$PLAYOS_MARKETPLACE_TOKEN" dist/game.gpk --json
```

The token is a Keycloak access token for an account with the `publisher`/`admin` role; do
not print it or embed the VPS service secret in the CLI. See [`packaging.md`](packaging.md)
and `playos-marketplace/docs/selfhost.md` for hosted-store details.

## Testing checklist

```sh
playos validate . --json
playos test .
playos build . --profile device --json
playos pkg package . game.gpk --json
playos pkg verify game.gpk
"$PLAYOS_SDK/scripts/smoke.sh"   # optional full SDK validation in an exported SDK
```

Do not claim device/sandbox/runtime verification from a CI compile job; use the device
loop or document the parked check in your release notes.
