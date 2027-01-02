# SPDX-License-Identifier: MIT
"""Stable SDK code catalogue (Sprint 137; recipe/generator codes S138).

Single source of truth for `playos explain`, `playos context --json` and drift
tests: every CLI `CliError` code, every `playos check` check ID and every
`playos asset check` finding ID. Adding a code/check/finding requires an entry
here (the drift tests fail otherwise).
"""

SCHEMA = "playos-explain-v1"

ERROR_CODES = [
    {"code": 'agents_write_failed', "kind": "error", "summary": 'Project AGENTS.md could not be written.', "hint": 'Check project directory permissions; pass --force to rewrite.', "doc": 'docs/agent-api.md', "cli_commands": ['new']},
    {"code": 'api_too_new', "kind": "error", "summary": 'Api too new.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'arch_mismatch', "kind": "error", "summary": 'Arch mismatch.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'artifact_missing', "kind": "error", "summary": 'Build succeeded but produced no game binary (bin/game or game).', "doc": 'docs/troubleshooting.md', "cli_commands": ['build']},
    {"code": 'artifact_not_executable', "kind": "error", "summary": 'The built game binary is not executable.', "doc": 'docs/troubleshooting.md', "cli_commands": ['build']},
    {"code": 'asset_write_failed', "kind": "error", "summary": 'A generated asset could not be written to the output path.', "hint": 'Pass a regular file path (parent directories are created); symlinks/directories are rejected.', "doc": 'docs/recipes.md', "cli_commands": ['asset generate']},
    {"code": 'auth_denied', "kind": "error", "summary": 'Authentication was denied.', "doc": 'docs/packaging.md', "cli_commands": ['auth', 'publish']},
    {"code": 'auth_expired', "kind": "error", "summary": 'Authentication session/token expired.', "hint": 'Re-run `playos auth login`.', "doc": 'docs/packaging.md', "cli_commands": ['auth', 'publish']},
    {"code": 'auth_failed', "kind": "error", "summary": 'Authentication failed.', "doc": 'docs/packaging.md', "cli_commands": ['auth', 'publish']},
    {"code": 'auth_offline', "kind": "error", "summary": 'Authentication service is unreachable.', "doc": 'docs/packaging.md', "cli_commands": ['auth', 'publish']},
    {"code": 'auth_required', "kind": "error", "summary": 'Publisher/account authentication is required.', "hint": 'Run `playos auth login` or pass --token.', "doc": 'docs/packaging.md', "cli_commands": ['publish', 'auth']},
    {"code": 'bad_merkle', "kind": "error", "summary": 'Bad merkle.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'base_mismatch', "kind": "error", "summary": 'Base mismatch.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'build_failed', "kind": "error", "summary": 'The build script exited non-zero.', "hint": 'Inspect the log_tail field in the JSON error.', "doc": 'docs/troubleshooting.md', "cli_commands": ['build', 'test']},
    {"code": 'build_start_failed', "kind": "error", "summary": 'The build script could not be started.', "hint": 'Check the SDK export and build script permissions.', "doc": 'docs/troubleshooting.md', "cli_commands": ['build']},
    {"code": 'build_system_missing', "kind": "error", "summary": 'Project has no CMakeLists.txt or meson.build.', "doc": 'docs/sdk.md', "cli_commands": ['build', 'test']},
    {"code": 'catalog_exists', "kind": "error", "summary": 'Catalog exists.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'checksum_mismatch', "kind": "error", "summary": 'Checksum mismatch.', "doc": 'docs/sdk.md', "cli_commands": ['sdk fetch-emulator', 'run']},
    {"code": 'checksum_required', "kind": "error", "summary": 'Checksum required.', "doc": 'docs/sdk.md', "cli_commands": ['sdk install', 'sdk use', 'sdk update', 'sdk list']},
    {"code": 'compositor_start_failed', "kind": "error", "summary": 'Nested compositor did not report readiness.', "hint": 'Inspect data/log/compositor.log.', "doc": 'docs/troubleshooting.md', "cli_commands": ['session']},
    {"code": 'device_protocol', "kind": "error", "summary": 'Devd protocol error.', "doc": 'docs/sdk.md', "cli_commands": ['deploy', 'run', 'logs']},
    {"code": 'device_unauthorized', "kind": "error", "summary": 'Devd tunnel/token authorization failed.', "doc": 'docs/sdk.md', "cli_commands": ['deploy', 'run', 'logs']},
    {"code": 'device_unreachable', "kind": "error", "summary": 'Dev device is unreachable over SSH.', "hint": 'Check the Ally IP/SSH connectivity.', "doc": 'docs/sdk.md', "cli_commands": ['deploy', 'run', 'logs']},
    {"code": 'download_failed', "kind": "error", "summary": 'Download failed.', "doc": 'docs/sdk.md', "cli_commands": ['sdk fetch-emulator', 'run']},
    {"code": 'download_too_large', "kind": "error", "summary": 'Download too large.', "doc": 'docs/sdk.md', "cli_commands": ['sdk fetch-emulator', 'run']},
    {"code": 'duplicate_path', "kind": "error", "summary": 'Duplicate path.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'emulator_failed', "kind": "error", "summary": 'Emulator run failed.', "doc": 'docs/sdk.md', "cli_commands": ['run', 'build']},
    {"code": 'emulator_runner_missing', "kind": "error", "summary": 'Emulator runner script is missing.', "hint": 'Re-export the SDK.', "doc": 'docs/sdk.md', "cli_commands": ['run']},
    {"code": 'error', "kind": "error", "summary": 'Generic CLI failure without a more specific code.', "hint": 'See the message and hint; run with --json for the structured error.', "doc": 'docs/sdk.md', "cli_commands": ['any']},
    {"code": 'file_not_found', "kind": "error", "summary": 'File not found.', "doc": 'docs/sdk.md', "cli_commands": ['new', 'build', 'validate', 'session']},
    {"code": 'game_start_timeout', "kind": "error", "summary": 'Game did not start in time for `session --screenshot`.', "hint": 'Check logs/lifecycle; increase --screenshot-timeout if startup is slow.', "doc": 'docs/session.md', "cli_commands": ['session']},
    {"code": 'hash_mismatch', "kind": "error", "summary": 'Hash mismatch.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'invalid_base_url', "kind": "error", "summary": 'Invalid base url.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'invalid_catalog', "kind": "error", "summary": 'Invalid catalog.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'invalid_catalog_signature', "kind": "error", "summary": 'Invalid catalog signature.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'invalid_channel', "kind": "error", "summary": 'Invalid channel.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'invalid_deltas_index', "kind": "error", "summary": 'Invalid deltas index.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'invalid_deltas_signature', "kind": "error", "summary": 'Invalid deltas signature.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'invalid_emulator_bundle', "kind": "error", "summary": 'Invalid emulator bundle.', "doc": 'docs/sdk.md', "cli_commands": ['sdk fetch-emulator', 'run']},
    {"code": 'invalid_header', "kind": "error", "summary": 'Invalid header.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'invalid_id', "kind": "error", "summary": 'Project id is not a safe reverse-DNS-style id.', "hint": 'Use letters/digits/._- (no path separators or whitespace).', "doc": 'docs/sdk.md', "cli_commands": ['new']},
    {"code": 'invalid_key', "kind": "error", "summary": 'Invalid key.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'invalid_manifest', "kind": "error", "summary": 'Manifest is missing required fields or has invalid values.', "hint": 'Run `playos validate <dir> --json` for per-field errors.', "doc": 'docs/sdk.md', "cli_commands": ['validate', 'check', 'build', 'session', 'pkg', 'store']},
    {"code": 'invalid_metadata', "kind": "error", "summary": 'Invalid metadata.', "doc": 'docs/sdk.md', "cli_commands": ['new', 'build', 'validate', 'session']},
    {"code": 'invalid_profile', "kind": "error", "summary": 'Unknown or unsupported build/run profile.', "hint": 'Supported profiles: device, desktop, emulator, session.', "doc": 'docs/sdk.md', "cli_commands": ['build', 'run', 'test']},
    {"code": 'invalid_project', "kind": "error", "summary": 'Not a valid project directory/lockfile input.', "doc": 'docs/sdk.md', "cli_commands": ['check', 'ci init', 'pkg']},
    {"code": 'invalid_sdk_bundle', "kind": "error", "summary": 'Invalid sdk bundle.', "doc": 'docs/sdk.md', "cli_commands": ['sdk install', 'sdk use', 'sdk update', 'sdk list']},
    {"code": 'invalid_signature', "kind": "error", "summary": 'Invalid signature.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'invalid_store_id', "kind": "error", "summary": 'Invalid store id.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'invalid_structure', "kind": "error", "summary": 'Invalid structure.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'invalid_timestamp', "kind": "error", "summary": 'Invalid timestamp.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'invalid_url', "kind": "error", "summary": 'Invalid url.', "doc": 'docs/sdk.md', "cli_commands": ['sdk fetch-emulator', 'run']},
    {"code": 'invalid_variant', "kind": "error", "summary": 'Unknown build variant.', "hint": 'Supported variants: es3, gl43, gles3, gl46.', "doc": 'docs/sdk.md', "cli_commands": ['build']},
    {"code": 'invalid_version', "kind": "error", "summary": 'Invalid version.', "doc": 'docs/sdk.md', "cli_commands": ['sdk install', 'sdk use', 'sdk update', 'sdk list']},
    {"code": 'key_create_failed', "kind": "error", "summary": 'Key create failed.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'key_exists', "kind": "error", "summary": 'Key exists.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'key_missing', "kind": "error", "summary": 'Key missing.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'key_not_found', "kind": "error", "summary": 'Key not found.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'key_unreadable', "kind": "error", "summary": 'Key unreadable.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'manifest_invalid', "kind": "error", "summary": 'Scaffolded project manifest failed validation.', "doc": 'docs/sdk.md', "cli_commands": ['new', 'validate']},
    {"code": 'manifest_mismatch', "kind": "error", "summary": 'Manifest mismatch.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'manifest_missing', "kind": "error", "summary": 'Manifest missing.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'manifest_unreadable', "kind": "error", "summary": 'Project manifest cannot be read as JSON.', "hint": 'Check manifest.json syntax and encoding.', "doc": 'docs/troubleshooting.md', "cli_commands": ['new', 'validate', 'check']},
    {"code": 'missing_executable', "kind": "error", "summary": 'Missing executable.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'missing_icon', "kind": "error", "summary": 'Missing icon.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'no_display', "kind": "error", "summary": 'No DISPLAY/WAYLAND_DISPLAY available for a desktop build/run.', "hint": 'Run in a graphical session or use the session profile.', "doc": 'docs/troubleshooting.md', "cli_commands": ['run', 'dev']},
    {"code": 'no_wayland_display', "kind": "error", "summary": 'Parent WAYLAND_DISPLAY is unset for `playos session`.', "hint": 'Run from a Wayland desktop/WSLg or start headless Weston.', "doc": 'docs/session.md', "cli_commands": ['session', 'run']},
    {"code": 'not_a_dev_device', "kind": "error", "summary": 'Target is not a PlayOS dev image with devd.', "doc": 'docs/sdk.md', "cli_commands": ['deploy', 'run', 'logs']},
    {"code": 'packaging_error', "kind": "error", "summary": 'Packaging error.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'project_missing', "kind": "error", "summary": 'Project directory does not exist or is not a directory.', "hint": 'Point at a valid project directory created by `playos new`.', "doc": 'docs/sdk.md', "cli_commands": ['new', 'validate', 'check', 'build', 'test']},
    {"code": 'recipe_invalid', "kind": "error", "summary": 'A selected or installed game-recipe-v1 document failed validation.', "hint": 'Run `playos check <dir> --json` and fix the recipe.valid evidence errors.', "doc": 'docs/recipes.md', "cli_commands": ['new']},
    {"code": 'report_write_failed', "kind": "error", "summary": 'Could not write the JSON report file.', "hint": 'Check the target path permissions/parent directory.', "doc": 'docs/troubleshooting.md', "cli_commands": ['check', 'asset check']},
    {"code": 'run_failed', "kind": "error", "summary": 'Launching the program/device game failed.', "doc": 'docs/sdk.md', "cli_commands": ['run', 'dev', 'deploy']},
    {"code": 'screenshot_failed', "kind": "error", "summary": 'Shell reported screenshot failure or produced an invalid PNG.', "hint": 'Inspect the shell log and data/profiles/*/screenshots.', "doc": 'docs/session.md', "cli_commands": ['session']},
    {"code": 'screenshot_timeout', "kind": "error", "summary": 'Shell did not report a new screenshot before the timeout.', "hint": 'Increase --screenshot-timeout or check compositor/screencopy support.', "doc": 'docs/session.md', "cli_commands": ['session']},
    {"code": 'sdk_not_installed', "kind": "error", "summary": 'Sdk not installed.', "doc": 'docs/sdk.md', "cli_commands": ['sdk install', 'sdk use', 'sdk update', 'sdk list']},
    {"code": 'sdk_script_missing', "kind": "error", "summary": 'Required SDK build script is missing.', "hint": 'Re-export the SDK (export-sdk.sh).', "doc": 'docs/sdk.md', "cli_commands": ['build']},
    {"code": 'serve_failed', "kind": "error", "summary": 'Serve failed.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'session_runtime_missing', "kind": "error", "summary": 'Host session payload binary (sdk/session/bin/*) is missing.', "hint": 'Run playos-refdistro/scripts/build-host-session.sh.', "doc": 'docs/session.md', "cli_commands": ['session']},
    {"code": 'session_start_failed', "kind": "error", "summary": 'playos-session did not create its sockets.', "hint": 'Inspect the session log in extra.log.', "doc": 'docs/session.md', "cli_commands": ['session']},
    {"code": 'shell_not_ready', "kind": "error", "summary": 'Shell process is not running so a session screenshot cannot be requested.', "hint": 'Check the shell log; the shell must be supervised and ready.', "doc": 'docs/session.md', "cli_commands": ['session']},
    {"code": 'signing_error', "kind": "error", "summary": 'Signing error.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'size_mismatch', "kind": "error", "summary": 'Size mismatch.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'source_missing', "kind": "error", "summary": 'Source missing.', "doc": 'docs/sdk.md', "cli_commands": ['sdk fetch-emulator', 'run']},
    {"code": 'store_error', "kind": "error", "summary": 'Store error.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'store_io_error', "kind": "error", "summary": 'Store io error.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'store_not_initialized', "kind": "error", "summary": 'Store not initialized.', "doc": 'docs/packaging.md', "cli_commands": ['store', 'publish']},
    {"code": 'target_not_directory', "kind": "error", "summary": 'Target path exists and is not a directory.', "doc": 'docs/sdk.md', "cli_commands": ['new']},
    {"code": 'target_not_empty', "kind": "error", "summary": 'Target directory is not empty; pass --force to scaffold into it.', "doc": 'docs/sdk.md', "cli_commands": ['new']},
    {"code": 'template_missing', "kind": "error", "summary": 'A canonical template directory is missing from the templates dir.', "hint": 'Re-export the SDK; the templates checkout is incomplete.', "doc": 'docs/sdk.md', "cli_commands": ['templates', 'new']},
    {"code": 'templates_missing', "kind": "error", "summary": 'Templates directory could not be resolved.', "hint": 'Export the SDK or set PLAYOS_TEMPLATES_DIR.', "doc": 'docs/sdk.md', "cli_commands": ['new', 'templates']},
    {"code": 'unknown_asset_kind', "kind": "error", "summary": 'The requested asset generator kind is not supported.', "hint": 'Available kinds: palette, icon, sprite, sfx, music, level.', "doc": 'docs/recipes.md', "cli_commands": ['asset generate']},
    {"code": 'unknown_code', "kind": "error", "summary": 'The requested explain code is not in the catalogue.', "hint": 'Run `playos context --json` to list error_codes.', "doc": 'docs/agent-api.md', "cli_commands": ['explain']},
    {"code": 'unknown_recipe', "kind": "error", "summary": 'The requested recipe pack is not bundled with the selected template.', "hint": 'Run `playos templates list --json` to see each template recipes list.', "doc": 'docs/recipes.md', "cli_commands": ['new']},
    {"code": 'unknown_template', "kind": "error", "summary": 'Template id is not a canonical PlayOS template.', "hint": 'Run `playos templates list --json` for valid ids.', "doc": 'docs/sdk.md', "cli_commands": ['new', 'templates']},
    {"code": 'unsafe_path', "kind": "error", "summary": 'Unsafe path.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'unsupported_build_system', "kind": "error", "summary": 'Project uses an external toolchain (Cargo/Zig) not handled by playos build.', "hint": 'See the template README / check-ffi-starters.sh.', "doc": 'docs/sdk.md', "cli_commands": ['build', 'test']},
    {"code": 'unsupported_file', "kind": "error", "summary": 'Unsupported file.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'unsupported_format', "kind": "error", "summary": 'Unsupported format.', "doc": 'docs/packaging.md', "cli_commands": ['pkg delta', 'pkg verify-delta']},
    {"code": 'unsupported_host', "kind": "error", "summary": 'Host platform is unsupported (native Windows/macOS).', "hint": 'Use Linux x86_64 or WSL2 (ADR-0026).', "doc": 'docs/troubleshooting.md', "cli_commands": ['build', 'sdk']},
    {"code": 'unsupported_platform', "kind": "error", "summary": 'SDK bundle platform/architecture mismatch.', "doc": 'docs/sdk.md', "cli_commands": ['sdk install', 'sdk use']},
    {"code": 'unsupported_profile', "kind": "error", "summary": 'Profile is not available for this project (e.g. Rust/Zig session).', "hint": 'Use --profile device or --profile desktop for external-toolchain projects.', "doc": 'docs/sdk.md', "cli_commands": ['build', 'test']},
    {"code": 'unsupported_provider', "kind": "error", "summary": 'CI provider is not supported (only github).', "doc": 'docs/ci.md', "cli_commands": ['ci init']},
    {"code": 'unsupported_store_url', "kind": "error", "summary": 'Store URL/directory form is not supported.', "doc": 'docs/packaging.md', "cli_commands": ['publish']},
    {"code": 'unsupported_type', "kind": "error", "summary": 'Unsupported type.', "doc": 'docs/packaging.md', "cli_commands": ['pkg']},
    {"code": 'unsupported_variant', "kind": "error", "summary": 'Variant is not supported by this project/template.', "hint": 'Use a template-specific variant: es3/gl43 or gles3/gl46.', "doc": 'docs/sdk.md', "cli_commands": ['build']},
    {"code": 'update_target_missing', "kind": "error", "summary": 'Update target missing.', "doc": 'docs/sdk.md', "cli_commands": ['sdk install', 'sdk use', 'sdk update', 'sdk list']},
    {"code": 'usage', "kind": "error", "summary": 'Usage or argument error (invalid option/subcommand/value).', "hint": 'Check `playos <command> --help`; use `--json` for machine output.', "doc": 'docs/sdk.md', "cli_commands": ['any']},
    {"code": 'version_conflict', "kind": "error", "summary": 'Version conflict.', "doc": 'docs/sdk.md', "cli_commands": ['sdk install', 'sdk use', 'sdk update', 'sdk list']},
    {"code": 'version_mismatch', "kind": "error", "summary": 'Version mismatch.', "doc": 'docs/sdk.md', "cli_commands": ['sdk install', 'sdk use', 'sdk update', 'sdk list']},
    {"code": 'workflow_exists', "kind": "error", "summary": 'CI workflow file already exists.', "hint": 'Pass --force to overwrite a generated workflow.', "doc": 'docs/ci.md', "cli_commands": ['ci init']},
    {"code": 'workflow_invalid', "kind": "error", "summary": 'Existing CI workflow was not generated by playos.', "hint": 'Pass --force to overwrite.', "doc": 'docs/ci.md', "cli_commands": ['ci init']},
    {"code": 'workflow_unreadable', "kind": "error", "summary": 'CI workflow file cannot be read.', "doc": 'docs/ci.md', "cli_commands": ['ci init']},
    {"code": 'workflow_write_failed', "kind": "error", "summary": 'Could not write the CI workflow file.', "doc": 'docs/ci.md', "cli_commands": ['ci init']},
]

CHECK_CODES = [
    {"code": 'manifest.valid', "kind": 'check', "summary": 'Manifest schema/required fields, types, safe id and api_version validity.', "doc": 'docs/sdk.md', "cli_commands": ['validate', 'check']},
    {"code": 'manifest.assets', "kind": 'check', "summary": 'Manifest icon is declared, a safe relative path and exists.', "doc": 'docs/assets.md', "cli_commands": ['check']},
    {"code": 'manifest.executable', "kind": 'check', "summary": 'Manifest executable is declared/present (or source project has a build system).', "doc": 'docs/sdk.md', "cli_commands": ['check']},
    {"code": 'paths.safe', "kind": 'check', "summary": 'Project paths are safe relative paths (no escapes/symlinks/unsafe names).', "doc": 'docs/sdk.md', "cli_commands": ['check']},
    {"code": 'package.hygiene', "kind": 'check', "summary": 'Project packaging hygiene (stray .gpk, build dirs, large files) produces warnings, never failure.', "doc": 'docs/packaging.md', "cli_commands": ['check', 'pkg']},
    {"code": 'security.secrets', "kind": 'check', "summary": 'No secret/credential files (.env, private keys, etc.) are shipped in the project.', "doc": 'docs/sdk.md', "cli_commands": ['check']},
    {"code": 'source.forbidden_runtime', "kind": 'check', "summary": 'Game sources do not access forbidden runtime paths/protocols directly; use libplayos.', "doc": 'docs/sdk.md', "cli_commands": ['check']},
    {"code": 'sdk.api_compatibility', "kind": 'check', "summary": 'Manifest api_version is compatible with the running SDK PLAYOS_API_VERSION.', "doc": 'docs/sdk.md', "cli_commands": ['check']},
    {"code": 'recipe.valid', "kind": 'check', "summary": 'data/recipe.json (when present) is a valid bounded game-recipe-v1 document with safe asset references.', "doc": 'docs/recipes.md', "cli_commands": ['check']},
]

ASSET_FINDING_CODES = [
    {"code": 'asset.manifest', "kind": 'asset-finding', "summary": 'Manifest is missing, unreadable, invalid JSON or not a JSON object.', "doc": 'docs/assets.md', "cli_commands": ['asset check']},
    {"code": 'asset.path', "kind": 'asset-finding', "summary": 'Unsafe/absolute path or symlink under a scanned directory or in the manifest icon path.', "doc": 'docs/assets.md', "cli_commands": ['asset check']},
    {"code": 'asset.icon', "kind": 'asset-finding', "summary": 'Manifest icon is undeclared, missing, not PNG, non-square, outside 32..1024 px or over 4 MiB.', "doc": 'docs/assets.md', "cli_commands": ['asset check']},
    {"code": 'asset.image', "kind": 'asset-finding', "summary": 'PNG/JPEG header invalid/truncated or dimensions outside 1..8192 px (or large-file warning).', "doc": 'docs/assets.md', "cli_commands": ['asset check']},
    {"code": 'asset.audio', "kind": 'asset-finding', "summary": 'Empty file or corrupt header for .wav/.ogg/.mp3/.flac, or unsupported audio-extension warning.', "doc": 'docs/assets.md', "cli_commands": ['asset check']},
    {"code": 'asset.shader', "kind": 'asset-finding', "summary": 'Empty/non-UTF-8/binary/oversized shader source, invalid .spv, or unknown file under shaders/ (warning).', "doc": 'docs/assets.md', "cli_commands": ['asset check']},
    {"code": 'asset.locale', "kind": 'asset-finding', "summary": 'Locale filename/UTF-8/JSON/duplicate/non-flat/key-limit/missing en.json errors; key parity/empty warnings.', "doc": 'docs/assets.md', "cli_commands": ['asset check']},
    {"code": 'asset.size', "kind": 'asset-finding', "summary": 'Too many scanned files (error) or large-file/skipped-deep-parse warning.', "doc": 'docs/assets.md', "cli_commands": ['asset check']},
]


def _build_catalogue():
    catalogue = {}
    for table in (ERROR_CODES, CHECK_CODES, ASSET_FINDING_CODES):
        for entry in table:
            item = dict(entry)
            if item.get("hint") is None:
                item.pop("hint", None)
            catalogue[item["code"]] = item
    return catalogue


CATALOGUE = _build_catalogue()


def lookup(code):
    """Return the catalogue entry for *code* or None."""
    if not isinstance(code, str):
        return None
    return CATALOGUE.get(code)


def all_entries():
    """Return all catalogue entries sorted by code (deterministic)."""
    return [CATALOGUE[c] for c in sorted(CATALOGUE)]


def explain(code):
    """Return a playos-explain-v1 object for *code* or None if unknown."""
    entry = lookup(code)
    if entry is None:
        return None
    out = {"schema": SCHEMA, "ok": True}
    out.update(entry)
    return out
