# Continuous integration for PlayOS SDK games

This guide shows a portable GitHub Actions workflow using the **published standalone SDK
bundle** and the `playos` CLI. It requires no PlayOS workspace, Buildroot checkout,
secrets or hardware. The workflow validates the game contract, builds (device/desktop),
runs the SDK's static checks and packages/verifies a `.gpk`. Device/emulator jobs are
optional and belong on a self-hosted/dev runner.

Generate the workflow with the CLI (Sprint 122):

```sh
playos ci init .                       # writes .github/workflows/playos-ci.yml
playos ci init . --sdk-version 0.3.51 --json
```

The generated file carries a marker and is idempotent: re-running with the same inputs
reports `unchanged`; a hand-written `.github/workflows/playos-ci.yml` is refused
(`workflow_exists`, exit 1) unless `--force` is passed. It contains no secrets.

## Workflow example

Replace `0.3.51` with the SDK/image version you target. Assets live on GitHub releases
published by `playos-refdistro` (`v<version>` for production, or the SDK bundle artifact
on the dev channel); set `sdk_bundle_url` in a manual run to point at a custom bundle
location. The default inputs follow `dev-v<version>`.

```yaml
name: playos-ci

on:
  push:
  pull_request:
  workflow_dispatch:
    inputs:
      sdk_version:
        description: PlayOS SDK release version
        required: false
        default: "0.3.51"
      sdk_bundle_url:
        description: Optional direct SDK bundle URL
        required: false
        default: ""

env:
  SDK_VERSION: ${{ github.event.inputs.sdk_version || '0.3.51' }}

jobs:
  check-build-package:
    runs-on: ubuntu-24.04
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
          SDK_BUNDLE_URL: ${{ github.event.inputs.sdk_bundle_url }}
        run: |
          set -euo pipefail
          base="https://github.com/PlayOS-Foundation/playos-refdistro/releases/download/dev-v${SDK_VERSION}"
          url="${SDK_BUNDLE_URL:-$base/playos-sdk-${SDK_VERSION}-linux-x86_64.tar.xz}"
          filename="$(basename "$url")"
          curl -fsSL -o "$filename" "$url"
          curl -fsSL -o "$filename.sha256" "$url.sha256"
          sha256sum -c "$filename.sha256"
          tar -xf "$filename"
          bundle="${filename%.tar.xz}"
          echo "PLAYOS_SDK=$PWD/$bundle/sdk" >> "$GITHUB_ENV"
          echo "PATH=$PWD/$bundle/sdk/bin:$PATH" >> "$GITHUB_ENV"

      - name: Verify project contract
        run: |
          set -euo pipefail
          playos doctor --verify-checksums --json
          playos sdk info --json
          playos validate . --json
          playos check . --json

      - name: Test and build supported profiles
        run: |
          set -euo pipefail
          playos test . --report playos-test-report.json --json

      - name: Package and verify .gpk
        run: |
          set -euo pipefail
          stage="$RUNNER_TEMP/playos-package"
          rm -rf "$stage"
          mkdir -p "$stage"
          tar --exclude=.git --exclude='build-*' --exclude='dist' \
              --exclude='*.gpk' --exclude='.playos-ci*' -cf - . \
            | tar -xf - -C "$stage"
          if [ -f build-device/bin/game ]; then
            mkdir -p "$stage/bin"
            cp build-device/bin/game "$stage/bin/game"
          fi
          playos pkg package "$stage" dist/game.gpk --json
          playos pkg verify dist/game.gpk \
            --key "$HOME/.playos/dev-key.pub" --json

      - name: Upload package and report artifacts
        uses: actions/upload-artifact@v4
        with:
          name: playos-gpk
          path: |
            dist/game.gpk
            playos-test-report.json
```

Notes:

- `playos check . --json` runs the read-only Sprint 122 contract checks (manifest,
  assets, executable/build-system rule, safe paths, package hygiene, secrets, forbidden
  runtime access, SDK API compatibility). `ok` is true iff no error-severity check failed;
  warnings do not fail the job. `playos test` runs the same static checks before building.
- `playos test . --report playos-test-report.json` writes the deterministic
  `playos-test-report-v1` report with `static`/`build`/`host`/`device` tiers. Device
  checks stay `parked`; host runtime probing is opt-in (`--runtime`), so the default CI
  job is compile-only.
- `playos pkg package` prefers `--key <seed-file>` or `PLAYOS_DEV_KEY`. If neither is set
  the CLI creates a local `~/.playos/dev-key.sec` on first use (dev-only) and its sibling
  `~/.playos/dev-key.pub` verifies the package. For a stable CI identity, provide a
  dedicated development key via a repository/CI secret and never commit it.
- Package from a clean staged copy that excludes build directories and stray `.gpk`
  files; place the staged device binary at the manifest's `executable` path
  (`bin/game` for the shipped templates).
- `--profile desktop` needs a display only for **running**; compile builds work headless
  in CI. If you run a desktop smoke, wrap it with `xvfb-run -a` and a timeout (what
  `playos test --runtime` does).
- Emulator/device jobs need extra resources (emulator image or a dev Ally with
  `playos-devd`). Keep them in a separate manually dispatched job and never put device
  SSH keys/tokens in PR workflows. Document expected parked checks instead of faking them.
- `sdl3-game` (Meson) supports `device`/`emulator` builds, not `desktop`; pass
  `--profile device` to `playos test` for that template.
- Exit codes: `0` success, `1` validation/check/build failure, `2` usage/unsupported.
  See [`sdk.md`](sdk.md) for details.

## Acceptance verdict (Sprint 139)

For generated or hand-written games, `playos test --acceptance` produces one
deterministic `playos-acceptance-v1` verdict nested in `playos-test-report-v1`:

```sh
playos test my-game --acceptance --acceptance-timeout 60 \
  --screenshot preview.png --report acceptance-report.json --json
```

Steps run in fixed order: `validate`, `check`, `asset_check`, `build:session`,
`session_smoke`, `screenshot`, `package_verify`, optional parked `host_profile`. The session
steps auto-start a private headless Weston when `WAYLAND_DISPLAY` is unset; when Weston is
unavailable they report `parked` with `completed:false` (add `--require-session` to make
that a failure). The screenshot step validates PNG signature/dimensions and a 1 KiB floor;
`package_verify` packages and verifies a temp `.gpk` copy (no project mutation). Exit is 0
only when required steps pass; `tiers.acceptance` is `pass`, `fail` or `parked`. Failed
steps include an actionable message/log excerpt and a `playos report` hint when that
optional command exists (otherwise `playos explain` guidance). In CI, run the acceptance
tier on a host with `weston` installed (or provide `WAYLAND_DISPLAY`); otherwise the
session/screenshot steps park honestly.

## Agent and MCP loop

The same CLI is the automation surface used by AI agents (Sprint 137):

```sh
playos context --json                 # compact SDK/API/limits/docs map (playos-sdk-context-v1)
playos test my-game --acceptance --json  # one acceptance verdict (Sprint 139)
playos explain <code> --json          # explain a CLI error, check ID or asset finding
playos mcp                            # stdio MCP server (JSON-RPC 2024-11-05, 17 sdk_* tools)
```

`playos context` and `explain` are deterministic and safe in CI logs (no timestamps or
secrets). `playos mcp` wraps the same project lifecycle for MCP-capable agents, with
bounded timeouts on build/test/session tools and no deploy/publish/auth tools. See
[`agent-api.md`](agent-api.md).

## Exported-SDK CI in `playos-refdistro`

The dev and production release workflows build the standalone SDK bundle and immediately
run an exported-SDK smoke against that artifact before upload: `doctor
--verify-checksums`, `sdk info`, `playos check` on a template, `smoke.sh`, `playos test
--report` on `sdk-reference`, and a clean package/verify round-trip with the dev key.
They record the SDK version and upload the report with the release artifacts. No Ally is
required.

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
playos check . --json
playos test . --report report.json
playos build . --profile device --json
playos pkg package . game.gpk --json
playos pkg verify game.gpk
"$PLAYOS_SDK/scripts/smoke.sh"   # optional full SDK validation in an exported SDK
```

Do not claim device/sandbox/runtime verification from a CI compile job; use the device
loop or document the parked check in your release notes.
