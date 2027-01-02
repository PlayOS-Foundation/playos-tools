# Packaging and static stores (`.gpk`, Sprint 93)

The PlayOS SDK CLI builds deterministic `.gpk` content packages, verifies them, and
manages v1 static stores (signed `catalog.json` + `.gpk` files). Normative contracts:
`playos-spec/src/package-format.md` (Part X), `store-tooling.md` (Part XIII),
`marketplace.md` (Part XI) and `store-client.md` (Part XII).

On-device `.gpk` installation is implemented by the S24 worker/`playos_store.h` and the
S119/S121 Store shell screens (see
[`../playos-spec/src/store-client.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/store-client.md)).
The commands below are host tooling for developers, CI and store operators; see
[`cookbook.md`](cookbook.md) and [`ci.md`](ci.md) for usage examples.

## Quick start

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
P="$PLAYOS_SDK/bin/playos"

# Package a built project (manifest.executable, e.g. bin/game, must exist in the project)
"$P" pkg package my-game my-game.gpk --json
"$P" pkg verify my-game.gpk
"$P" pkg inspect my-game.gpk --files

# Static store v1
"$P" store init my-store --store-id community
"$P" store add my-store my-game.gpk --base-url https://store.example/
"$P" store verify my-store
"$P" store serve my-store --host 0.0.0.0 --port 8080

# Publisher (static store directory, or hosted API-first marketplace)
"$P" publish --store my-store my-game.gpk --base-url https://store.example/
"$P" publish --store https://store.playos.dev --token "$TOKEN" my-game.gpk --json
```

All commands accept `--json`: exactly one JSON object is written to stdout for success
and failure (diagnostics on stderr). See `docs/sdk.md` for the general CLI contract.

## Commands

| Command | Purpose |
|---|---|
| `playos pkg package <project-dir> <out.gpk> [--key FILE]` | Validate `manifest.json`, collect project files (`.pkgignore`/dotfile/`*.gpk`/symlink rules), canonicalize the manifest blob, build the sorted file list + Merkle root + canonical header, sign the package range with Ed25519, write atomically. Fails if `manifest.executable` is not among the packaged files. |
| `playos pkg verify <file.gpk> [--key PUB] [--arch x86_64]` | Verify structure/bounds, header schema, compatibility (`api_too_new`/`arch_mismatch`), signature (default bundled dev key), per-file size/SHA-256, Merkle root and manifest consistency. |
| `playos pkg inspect <file.gpk> [--files]` | Print the pretty header and file table (`--files` lists paths only); does not verify the signature. |
| `playos store keygen <store-dir> [--force]` | Create `store.key.sec` (0600 hex seed) and `store.key.pub` (raw 32 bytes); prints the base64 public key. |
| `playos store init <store-dir> [--store-id ID]` | Create a schema-valid catalog (`catalog_version:1`, `store_id` default dir basename, `generated_at`, empty `items`, unsigned `signature:""`) and generate keys if absent. |
| `playos store add <store-dir> <file.gpk> [--base-url URL] [--key PUB]` | Full-verify the package, copy it to `<store>/<app_id>-<version>.gpk`, update/replace the item (`min_api` from header, `.gpk` size/sha256, URL = base URL + filename) and re-sign the catalog. |
| `playos store sign-catalog <store-dir> [--generated-at TS]` | Re-sign `catalog.json` (canonical JSON with `signature` omitted); `generated_at` accepts `YYYY-MM-DDTHH:MM:SSZ` or `SOURCE_DATE_EPOCH`. |
| `playos store verify <store-dir> [--key PUB]` | Validate the catalog schema, verify the store signature and check local package sizes/SHA-256 (missing local packages are reported as skipped). |
| `playos store serve <store-dir> [--host 0.0.0.0] [--port 8080]` | Dev/LAN static HTTP server (no auth/TLS); prints `catalog_url` + base64 public key (`--json` prints one startup object). `--port 0` is accepted for tests. |
| `playos publish --store <store-dir> <file.gpk> [--base-url URL] [--key PUB]` | v1 static-store publisher: stage + add/sign a local store checkout; no git or network operations are performed. |
| `playos auth login [--issuer URL] [--store URL] [--no-browser] [--json]` | Sign the CLI in to PlayOSUniverse using the public `playos-cli` client (OAuth 2.0 device grant, RFC 8628). Prints/emits the verification URL + user code, polls until approved, and caches tokens atomically at `$XDG_CONFIG_HOME/playos/auth.json` (fallback `~/.config/playos/auth.json`, mode `0600` in a `0700` dir). Tokens are never printed. |
| `playos auth status [--json]` | Report issuer, username/subject, expiry, default store and cache permissions (never tokens); exit 1 with `auth_required` when not signed in. |
| `playos auth logout [--json]` | Best-effort refresh-token revocation, then delete the cache; succeeds when not signed in. |
| `playos publish --store <http(s)-url> [--token <token>] [--channel dev\|beta\|prod]... [--release-notes-file FILE] [--category SLUG]... [--no-publish] [--json] <file.gpk>` | hosted API-first publisher (Sprint 117/126): streams the `.gpk` as multipart to `/api/v1/marketplace/packages` (`Authorization: Bearer`; token order `--token` > `PLAYOS_MARKETPLACE_TOKEN` > cached `playos auth` token, refreshed once), then calls the channel publish endpoints unless `--no-publish` (default channel `prod`; `dev`/`beta` use `/channels/{channel}/publish`). Validates `--release-notes-file` (≤ 4000 UTF-8 bytes) and `--category` (≤ 8 slugs) and sends them as multipart fields. Prints `store`, `app_id`, `version`, `sha256`, `size`, `status`, `catalog_url`, `filename`, `download_url`, plus `channels`, `release_notes`, `categories` and `channel_catalog_urls` when present. Server errors map to `unauthorized`, `forbidden_publisher`, `package_conflict`, `payload_too_large`, `not_found`, `invalid_channel`, `invalid_metadata`, validation codes (`invalid_signature`, `invalid_manifest`, `hash_mismatch`, …) or `invalid_package`/`store_error`. |

## Determinism and package contents

- Container: `GPK1` + little-endian `u32 header_len` + header JSON (with
  `"format": "gpk-1"`, `"sig_alg": "ed25519"`) + blobs in `files` order +
  little-endian `u32 sig_len` (64) + raw 64-byte Ed25519 (`ed25519`) signature.
- Canonical JSON: sorted keys, compact separators (`","`/`":"`), UTF-8, no trailing
  newline. The header is serialized canonically; the `manifest.json` blob is the
  canonical JSON of `installed_manifest` (the parsed project manifest, so pretty vs
  compact project manifests produce identical packages).
- `files` are sorted byte-wise by UTF-8 path; each entry is `{path, size, sha256}`
  (lowercase hex). Merkle leaf = `SHA256(path || 0x00 || blob)`; parent =
  `SHA256(left || right)`; odd nodes are promoted unchanged; root = lowercase hex.
- No timestamps, file modes or compression are stored: identical inputs (same
  manifest/key/files) produce byte-identical packages across paths and mtimes.
- File collection: all regular files under the project except `*.gpk`, any path with
  a segment starting with `.` (`.git/`, `.pkgignore`, `.DS_Store`, ...), and `.pkgignore`
  patterns (one glob per line, `#` comments/blank lines ignored, matched against the
  POSIX relative path with `fnmatchcase`; trailing `/` excludes a directory subtree;
  no negation). `manifest.json` is stored canonically. Symlinks, non-regular files,
  unsafe paths (`..`, absolute, backslash, control characters) and duplicate paths are
  rejected; if the output is inside the project it is excluded from collection.
- Signing/verification streams the signed range and file payloads (no whole-package
  load); Ed25519 is a vendored stdlib-only RFC 8032 implementation.

## Delta packages and `deltas.json` (Sprint 132)

Signed delta updates (`.gpd`, `gpd-1`) are built with `playos pkg delta
--from old.gpk --to new.gpk -o delta.gpd [--key KEY]` and verified with
`playos pkg verify-delta delta.gpd [--base-dir INSTALLED_DIR]`. Deltas use
content-defined chunk copy/insert recipes, bind the base/target package SHA-256
and Merkle root, and are signed with the platform/package key.

- `playos publish --store <https-url|static-dir> new.gpk` automatically
  generates/uploads `deltas.json` (`store-deltas-v1`) entries and `.gpd` files
  when a previous version exists; `--delta-from old.gpk`, `--no-delta`, and
  `--delta-key` control the behavior. `playos store add`/`publish` static stores
  write `deltas/<app_id>/<from>-to-<to>.gpd` + signed `deltas.json`; `playos
  store verify` validates `deltas.json` signature/schema and local `.gpd`
  hashes when present.
- `catalog-v1` is unchanged: older devices ignore `deltas.json` and keep using
  full `.gpk` downloads. Device worker fallback and `base_mismatch`/
  `catalog_mismatch` handling are specified in Part X §7.1 / Part XII.

## Keys and dev-key compatibility

- Secret key files are Ed25519 seeds as 64 hex characters + newline (mode `0600`),
  matching `playos-refdistro/keys/dev/manifest-key.sec` and `store.key.sec`. Public
  keys are raw 32 bytes (`manifest-key.pub`, `store.key.pub`); hex or base64 are
  accepted when reading, and store public keys are printed as standard base64.
- `pkg package` signing key resolution: `--key <seed-file>` > `PLAYOS_DEV_KEY` >
  `~/.playos/dev-key.sec`. The default key is created on first use (seed `0600` plus
  `~/.playos/dev-key.pub` raw 32 bytes) and its base64 public key is printed/reported.
  Private seeds are never printed or logged.
- `pkg verify` default public key is the bundled dev key byte-equal to
  `playos-init/src/security/game_key.h` and `playos-refdistro/keys/dev/manifest-key.pub`.
  Packages signed with `~/.playos/dev-key.sec` verify with
  `--key ~/.playos/dev-key.pub`; packages signed with the repo dev key
  (`--key playos-refdistro/keys/dev/manifest-key.sec`) verify with the default key.
- `store add`/`publish` verify packages with the dev key by default; pass `--key PUB`
  to verify packages signed by another key.
- Never commit generated `.gpk` files or store secret keys (`.gitignore` covers
  `*.gpk`, `store.key.sec`, `store.key.pub`). Test keys are created in temp directories.
- Production/platform key rotation remains a release-engineering concern; the tools
  accept `--key` everywhere. The dev key is development-only.

## Store catalog v1

`catalog.json` satisfies `playos-spec/schemas/catalog-v1.json`:
`catalog_version:1`, `store_id`, `generated_at` (UTC `YYYY-MM-DDTHH:MM:SSZ`; override
with `--generated-at` or `SOURCE_DATE_EPOCH` for reproducible CI), `items` sorted by
`(app_id, version)`, and `signature`. Each item has `app_id`, `type`, `version`,
`size` (the `.gpk` file size), `sha256` (the `.gpk` file digest), `url`
(`--base-url` + `<app_id>-<version>.gpk`; default base URL
`http://127.0.0.1:8080/`, inferred from an existing item's URL on later adds),
`min_api` (header `api_version`) and optional `name`/`description`. The signature is
standard base64 of the raw Ed25519 signature over canonical JSON with `signature`
omitted. An initialized store is unsigned (`signature: ""`) until `store add` or
`store sign-catalog`.

## Errors and exit codes

Canonical `pkg verify` error codes: `unsupported_format`, `invalid_structure`,
`invalid_header`, `invalid_manifest`, `manifest_missing`, `manifest_mismatch`,
`unsafe_path`, `duplicate_path`, `unsupported_type`, `api_too_new`, `arch_mismatch`,
`invalid_signature`, `size_mismatch`, `hash_mismatch`, `bad_merkle`. Verification order:
structure/bounds → header/schema → compatibility (format/type/api/arch) → signature →
per-file size/SHA-256 → Merkle → manifest consistency. On-device client error names
(Part XII §6) map to these (`package_unsupported_format`, `package_signature_invalid`,
`package_hash_mismatch`; `api_too_new`/`arch_mismatch` unchanged). Store catalog
errors: `invalid_catalog`, `invalid_catalog_signature`, `store_not_initialized`,
`key_exists`, `catalog_exists`, `invalid_base_url`, `unsupported_store_url`;
hosted publishing (Sprint 117/126) adds `unauthorized`, `forbidden_publisher`,
`package_conflict`, `payload_too_large`, `not_found`, `invalid_channel`,
`invalid_metadata`, `auth_required`, `auth_expired`, `auth_denied`,
`invalid_package`, `store_error` (server validation codes such as `invalid_signature`, `invalid_manifest`,
`manifest_mismatch`, `hash_mismatch`, `bad_merkle`, `unsafe_path`, `api_too_new`,
`arch_mismatch` are preserved); package-store item mismatches reuse `size_mismatch` /
`hash_mismatch`. `--token` with a local directory is a usage error (`usage`), and an
`http(s)` store without `--token`/`PLAYOS_MARKETPLACE_TOKEN` exits 2 `usage`.

Exit codes (command-specific; see `docs/sdk.md`): global usage/argparse `2`;
`pkg package` `0` ok / `2` invalid manifest or usage / `3` packaging error / `4`
signing error; `pkg verify` `0` ok / `1` verification failure / `2` usage;
`pkg inspect` `0` ok / `1` unreadable or invalid structure / `2` usage;
`store keygen|init|add|sign-catalog|verify` `0` ok / `1` runtime or verification
failure / `2` usage; `publish` `0` ok / `1` runtime or verification failure / `2`
usage or unsupported `--token`/store URL. `playos validate` keeps its S91 code (`1`
on invalid manifest).

## CI snippet

```sh
P="$PLAYOS_SDK/bin/playos"
work="$(mktemp -d)"
"$P" pkg package my-game "$work/app.gpk" --key keys/dev/manifest-key.sec --json
"$P" pkg verify "$work/app.gpk"
"$P" store init "$work/store" --store-id ci
"$P" store add "$work/store" "$work/app.gpk" --base-url https://store.example/
"$P" store verify "$work/store"
```

The `sdk-verify` GitHub workflow runs a temporary-key package/store round-trip
without an exported SDK or committed secrets.

A verified package can be deployed to a development device with
`playos deploy app.gpk --host <ally> [--key <pub>]` (Sprint 94; dev images only): the CLI
verifies it with the same reader, extracts (`package.extract_package`: manifest executable
`0755`, other files `0644`), pushes the ustar and installs atomically through `devd`
`games_deploy`. Unverified or tampered packages are rejected before any upload.

## Not in this sprint

- On-device `.gpk` install/update client and shell store UI (S24+/future); dev-image
  deployment is covered by Sprint 94 (`playos deploy file.gpk`).
- Hosted store API (`publish --token`), git auto-commit/push, store payments/accounts.
- File-mode/executable-bit storage: packages carry no modes; a future on-device
  installer must mark `manifest.executable` executable on extraction.
- Delta downloads (Merkle hooks are reserved).

## License metadata (Sprint 154)

`manifest.json` may include an optional `license` string (SPDX identifier or short
expression, 1–200 characters, no control characters/surrounding whitespace). The SDK
validator accepts it and it is propagated to the Store's app-level `license` metadata by
`playos publish` when the publisher has not already set a metadata license. The Store app
page displays the publisher's license (falling back to “License not specified”) and links
to https://playos.dev/licenses.html; the PlayOS code license does not apply to your game.
