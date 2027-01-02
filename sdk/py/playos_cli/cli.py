# SPDX-License-Identifier: MIT
"""`playos` CLI argument parsing, JSON/output contract and exit codes."""

import argparse
import json
import os
import sys
from pathlib import Path

import shutil
import subprocess

from . import (__version__, acceptance as acceptance_mod, asset, assetgen, auth, build, check, ci_init, codes, context,
               delta, deploy, doctor, emulator, host, lock, manifest, package,
               project_agents, run, sdk_info, sdk_manager, mcp as mcp_mod,
               session as session_mod, store, templates, workbench)
from .errors import CliError

_JSON_MODE = False
EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
_CATEGORY_RE = __import__("re").compile(r"^[a-z0-9][a-z0-9-]{0,23}$")


def _json_out(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")


class PlayOSArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        if _JSON_MODE:
            _json_out({"ok": False, "error": {"code": "usage", "message": message}})
            raise SystemExit(EXIT_USAGE)
        super().error(message)


def _add_json(parser):
    parser.add_argument("--json", action="store_true", dest="as_json",
                        help="emit one JSON object on stdout")


def _add_device_args(parser, *, build=False, key=False, replace=False):
    parser.add_argument("--host", help="dev device SSH host (e.g. Ally IP)")
    parser.add_argument("--ssh-user", default="root")
    parser.add_argument("--ssh-port", type=int, default=22)
    parser.add_argument("--token", help="devd token (default: fetched over SSH)")
    parser.add_argument("--token-file")
    parser.add_argument("--direct", action="store_true",
                        help="connect to --host/--port directly (tests/local tunnel)")
    parser.add_argument("--port", type=int, default=7788)
    if build:
        grp = parser.add_mutually_exclusive_group()
        grp.add_argument("--build", action="store_true",
                         help="build the device profile before deploy (default)")
        grp.add_argument("--no-build", action="store_true",
                         help="use the existing device build")
    if key:
        parser.add_argument("--key", dest="key",
                            help=".gpk verification key (default: bundled dev key)")
    if replace:
        parser.add_argument("--replace-running", action="store_true",
                            help="terminate a running same-id game before deploy")


def _device_kwargs(args):
    return {
        "host": getattr(args, "host", None),
        "direct": bool(getattr(args, "direct", False)),
        "port": getattr(args, "port", 7788),
        "token": getattr(args, "token", None),
        "token_file": getattr(args, "token_file", None),
        "ssh_user": getattr(args, "ssh_user", "root"),
        "ssh_port": getattr(args, "ssh_port", 22),
    }


def build_parser():
    parser = PlayOSArgumentParser(
        prog="playos",
        description="PlayOS SDK project lifecycle CLI (templates, new, validate, check, "
                    "asset, context, explain, mcp, build, run, session, dev, deploy, logs, "
                    "profile, bench, crash, test, ci, doctor, sdk info/fetch-emulator, pkg, "
                    "store, auth, publish).",
    )
    parser.add_argument("--version", action="version", version=f"playos {__version__}")
    sub = parser.add_subparsers(dest="command", parser_class=PlayOSArgumentParser)

    # templates list
    p_templates = sub.add_parser("templates", help="list canonical templates")
    tsub = p_templates.add_subparsers(dest="templates_action", required=True,
                                      parser_class=PlayOSArgumentParser)
    p_tlist = tsub.add_parser("list", help="list canonical templates")
    _add_json(p_tlist)

    # new
    p_new = sub.add_parser("new", help="create a project from a template")
    p_new.add_argument("template", help="template id (gl-wsi, raylib-game, raylib-2d-starter, sdl3-game, vulkan-wsi)")
    p_new.add_argument("dir", help="target project directory")
    p_new.add_argument("--id", dest="project_id", help="manifest id (default: directory name)")
    p_new.add_argument("--name", help="manifest display name (default: directory name)")
    p_new.add_argument("--version", dest="version", help="manifest version (default: template)")
    p_new.add_argument("--description", help="manifest description (default: template)")
    p_new.add_argument("--recipe", help="bundled recipe pack id (raylib-recipe; default arcade-dodge)")
    p_new.add_argument("--force", action="store_true", help="copy into a non-empty directory")
    _add_json(p_new)

    # validate
    p_val = sub.add_parser("validate", help="validate a project manifest")
    p_val.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_val.add_argument("--installed", action="store_true",
                       help="also check id==directory and the payload executable")
    _add_json(p_val)

    # check (Sprint 122)
    p_check = sub.add_parser("check", help="run read-only PlayOS game contract checks")
    p_check.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_check.add_argument("--report", help="write playos-test-report-v1 JSON report to FILE")
    _add_json(p_check)

    # asset (Sprint 130): read-only content validation
    p_asset = sub.add_parser("asset", help="validate and prepare project assets")
    asset_sub = p_asset.add_subparsers(dest="asset_action", required=True,
                                       parser_class=PlayOSArgumentParser)
    p_asset_check = asset_sub.add_parser(
        "check", help="validate assets, audio, shaders and locales")
    p_asset_check.add_argument("dir", nargs="?", default=".",
                               help="project directory (default: cwd)")
    p_asset_check.add_argument("--report",
                               help="write playos-asset-check-v1 JSON report to FILE (- = stdout)")
    _add_json(p_asset_check)
    p_asset_generate = asset_sub.add_parser(
        "generate", help="generate deterministic procedural assets (Sprint 138)")
    p_asset_generate.add_argument("kind", help="palette, icon, sprite, sfx, music or level")
    p_asset_generate.add_argument("--seed", required=True, type=int,
                                  help="seed integer 0..4294967295 (same seed = identical bytes)")
    p_asset_generate.add_argument("--out", required=True, help="output file path (parent dirs created)")
    _add_json(p_asset_generate)

    # context / explain / mcp (Sprint 137): agent-native surface
    p_context = sub.add_parser(
        "context", help="print the machine-readable SDK context pack")
    p_context.add_argument("--format", choices=["json", "markdown"],
                           help="output format (default markdown; --json = --format json)")
    p_context.add_argument("--template", help="scope context to one canonical template id")
    _add_json(p_context)

    p_explain = sub.add_parser(
        "explain", help="explain a stable CLI/check/asset-finding code")
    p_explain.add_argument("code", help="error, check or asset finding code")
    _add_json(p_explain)

    sub.add_parser("mcp", help="run the stdio MCP server exposing SDK project tools")

    # build
    p_build = sub.add_parser("build", help="build for device, desktop, emulator or session (build-only)")
    p_build.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_build.add_argument("--profile", required=True, help="device, desktop, emulator or session")
    p_build.add_argument("--variant", help="gles3, gl46 (gl-wsi) or es3, gl43 (raylib-game/raylib-2d-starter)")
    p_build.add_argument("--build-dir", help="build directory (default: <project>/build-<profile>)")
    _add_json(p_build)

    # run
    p_run = sub.add_parser("run", help="run a built project on desktop, emulator, a dev device or a hosted session")
    p_run.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_run.add_argument("--profile", required=True, help="desktop, emulator, device or session")
    p_run.add_argument("--variant", help="build variant when building")
    p_run.add_argument("--build-dir", help="build directory")
    grp = p_run.add_mutually_exclusive_group()
    grp.add_argument("--build", action="store_true", help="build before running (default)")
    grp.add_argument("--no-build", action="store_true", help="use the existing build")
    p_run.add_argument("--timeout", help="emulator/device run timeout seconds (device default 10, 0 = no tail)")
    p_run.add_argument("--display", help="emulator display: none or sdl")
    p_run.add_argument("--gamepad", help="emulator host evdev device")
    p_run.add_argument("--keep", action="store_true", help="emulator: keep disks/logs")
    p_run.add_argument("--lines", type=int, default=50,
                       help="device: log lines to keep/tail (default 50)")
    _add_device_args(p_run, replace=True)
    _add_json(p_run)

    # session (Sprint 135): desktop-hosted PlayOS session
    p_session = sub.add_parser(
        "session",
        help="start the desktop-hosted PlayOS session (compositor + shell + overlay)")
    p_session.add_argument("dir", nargs="?", default=None,
                           help="optional project directory to stage (and launch with --launch)")
    p_session.add_argument("--variant", help="build variant when building")
    p_session.add_argument("--build-dir", help="build directory")
    grp = p_session.add_mutually_exclusive_group()
    grp.add_argument("--build", action="store_true",
                     help="build the session profile first (default when dir is given)")
    grp.add_argument("--no-build", action="store_true",
                     help="use the existing session build")
    p_session.add_argument("--size", default=session_mod.DEFAULT_SIZE,
                           help="nested window size WxH (default 1280x720)")
    p_session.add_argument("--no-overlay", action="store_true",
                           help="do not start the overlay (no on-screen keyboard)")
    p_session.add_argument("--overlay", help="path to the playos-overlay binary")
    p_session.add_argument("--launch", action="store_true",
                           help="launch the staged project right away")
    p_session.add_argument("--timeout",
                           help="exit after N seconds (default: run until closed)")
    p_session.add_argument("--screenshot",
                           help="capture a PNG via the shell SIGUSR1 screencopy path, then stop")
    p_session.add_argument("--screenshot-timeout", type=float, default=10.0,
                           help="seconds to wait for readiness/launch/capture (default 10)")
    _add_json(p_session)

    # deploy / logs (Sprint 94: dev device only)
    p_deploy = sub.add_parser("deploy", help="deploy a project or verified .gpk to a dev device")
    p_deploy.add_argument("input", help="project directory or .gpk package")
    p_deploy.add_argument("--variant", help="build variant when building")
    p_deploy.add_argument("--build-dir", help="build directory")
    _add_device_args(p_deploy, build=True, key=True, replace=True)
    _add_json(p_deploy)

    p_logs = sub.add_parser("logs", help="show or follow a game's log from a dev device")
    p_logs.add_argument("id", help="game id")
    p_logs.add_argument("--profile", default="device", help="device")
    p_logs.add_argument("--follow", action="store_true", help="follow log lines until Ctrl-C")
    p_logs.add_argument("--lines", type=int, default=50, help="log lines (default 50)")
    p_logs.add_argument("--level")
    p_logs.add_argument("--grep")
    p_logs.add_argument("--since-boot", action="store_true")
    _add_device_args(p_logs)
    _add_json(p_logs)

    # dev / profile / bench / crash (Sprint 123 workbench)
    p_dev = sub.add_parser("dev", help="watch, rebuild and relaunch a project (desktop, session or dev device)")
    p_dev.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_dev.add_argument("--profile", required=True, choices=["desktop", "session", "device"],
                       help="desktop preview, hosted session or dev device cycle")
    p_dev.add_argument("--variant", help="build variant when building")
    p_dev.add_argument("--build-dir", help="build directory")
    p_dev.add_argument("--debounce-ms", type=float, default=300.0,
                       help="watch debounce in milliseconds (default 300)")
    p_dev.add_argument("--once", action="store_true",
                       help="run one build/deploy/run cycle and exit")
    p_dev.add_argument("--max-builds", type=int, default=0,
                       help="stop after N cycles including the initial one (0 = unlimited)")
    _add_device_args(p_dev, replace=True)
    _add_json(p_dev)

    p_profile = sub.add_parser("profile", help="capture a cross-role performance profile from a dev device")
    p_profile.add_argument("--seconds", type=float, default=10.0,
                           help="capture duration seconds (1-300, default 10)")
    p_profile.add_argument("--target", action="append", dest="targets",
                           help="shell|game|overlay|game:<id> (repeatable; default all)")
    p_profile.add_argument("--label", help="report label")
    p_profile.add_argument("--out", dest="out_json",
                           help="download the report JSON to this host path")
    p_profile.add_argument("--csv", dest="out_csv",
                           help="download the report CSV to this host path")
    _add_device_args(p_profile)
    _add_json(p_profile)

    p_bench = sub.add_parser("bench", help="measure real FPS/frame stats from a dev device")
    p_bench.add_argument("--duration-ms", type=int, default=2000,
                         help="measurement window milliseconds (default 2000)")
    p_bench.add_argument("--target", help="shell|compositor|overlay|game|game:<id> (default shell)")
    _add_device_args(p_bench)
    _add_json(p_bench)

    p_crash = sub.add_parser("crash", help="crash triage from a dev device (dmesg, cores, log context)")
    p_crash.add_argument("--lines", type=int, default=200,
                         help="kernel log lines (10-500, default 200)")
    _add_device_args(p_crash)
    _add_json(p_crash)

    # test (Sprint 91 + S122 report/tiers)
    p_test = sub.add_parser("test", help="validate, check and build the supported profiles")
    p_test.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_test.add_argument("--variant", help="build variant")
    p_test.add_argument("--profile", action="append", dest="profiles",
                        choices=["device", "desktop", "emulator", "session"],
                        help="profile to build (repeatable; default device+desktop)")
    p_test.add_argument("--report", help="write playos-test-report-v1 JSON report to FILE")
    p_test.add_argument("--runtime", action="store_true",
                        help="run a bounded desktop host runtime probe")
    p_test.add_argument("--runtime-timeout", type=float, default=3.0,
                        help="host runtime probe timeout seconds (default 3)")
    p_test.add_argument("--acceptance", action="store_true",
                        help="run the generated-game acceptance tier (S139)")
    p_test.add_argument("--acceptance-timeout", type=float, default=acceptance_mod.DEFAULT_TIMEOUT,
                        help="acceptance session/screenshot/package timeout seconds (default 60)")
    p_test.add_argument("--screenshot",
                        help="acceptance: save the captured screenshot to FILE")
    p_test.add_argument("--screenshot-dir",
                        help="acceptance: save the captured screenshot under DIR")
    p_test.add_argument("--require-session", action="store_true",
                        help="acceptance: fail when session/screenshot cannot run")
    p_test.add_argument("--keep", action="store_true",
                        help="acceptance: keep the temporary acceptance artifacts")
    _add_json(p_test)

    # ci init (Sprint 122)
    p_ci = sub.add_parser("ci", help="CI workflow helpers")
    ci_sub = p_ci.add_subparsers(dest="ci_action", required=True,
                                 parser_class=PlayOSArgumentParser)
    p_ci_init = ci_sub.add_parser("init", help="write a GitHub Actions workflow for this project")
    p_ci_init.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_ci_init.add_argument("--provider", default="github", choices=["github"])
    p_ci_init.add_argument("--sdk-version", dest="sdk_version",
                           help="SDK release version used by the generated workflow")
    p_ci_init.add_argument("--force", action="store_true",
                           help="overwrite an existing workflow not generated by playos")
    _add_json(p_ci_init)

    # lock update (Sprint 128)
    p_lock = sub.add_parser("lock", help="project lockfile helpers")
    lsub = p_lock.add_subparsers(dest="lock_action", required=True,
                                parser_class=PlayOSArgumentParser)
    p_lock_update = lsub.add_parser("update", help="write/refresh playos.lock.json")
    p_lock_update.add_argument("dir", nargs="?", default=".",
                               help="project directory (default: cwd)")
    p_lock_update.add_argument("--sdk-sha256", dest="sdk_sha256",
                               help="record the SDK bundle archive SHA-256")
    _add_json(p_lock_update)

    # doctor
    p_doc = sub.add_parser("doctor", help="check SDK and host prerequisites")
    p_doc.add_argument("--verify-checksums", action="store_true",
                       help="verify sdk-manifest checksums.sha256 entries")
    p_doc.add_argument("--project", help="also check playos.lock.json compatibility for DIR")
    _add_json(p_doc)

    # sdk info
    p_sdk = sub.add_parser("sdk", help="SDK information")
    ssub = p_sdk.add_subparsers(dest="sdk_action", required=True,
                                parser_class=PlayOSArgumentParser)
    p_info = ssub.add_parser("info", help="show SDK root/version/template information")
    _add_json(p_info)

    p_fetch = ssub.add_parser(
        "fetch-emulator",
        help="download, verify and cache an emulator payload archive")
    p_fetch.add_argument("source",
                         help="archive URL (https/file/loopback http) or local path")
    p_fetch.add_argument("--sha256", required=True,
                         help="expected SHA-256 of the archive (64 hex)")
    p_fetch.add_argument("--version", help="cache version label (default from filename)")
    p_fetch.add_argument("--force", action="store_true",
                         help="re-fetch even when a valid cached payload exists")
    _add_json(p_fetch)

    p_sinstall = ssub.add_parser("install", help="download/verify/install a standalone SDK bundle")
    p_sinstall.add_argument("target", help="version, bundle archive path or URL")
    p_sinstall.add_argument("--url", help="bundle URL (overrides the default release URL)")
    p_sinstall.add_argument("--sha256", help="expected archive SHA-256 (64 hex)")
    p_sinstall.add_argument("--channel", choices=["dev", "prod"], default="dev")
    p_sinstall.add_argument("--force", action="store_true",
                            help="replace an installed version with a different checksum")
    _add_json(p_sinstall)

    p_suse = ssub.add_parser("use", help="activate an installed SDK version from the cache")
    p_suse.add_argument("version", nargs="?", help="installed SDK version")
    p_suse.add_argument("--unset", action="store_true",
                        help="clear the active SDK selection (fall back to launcher/PLAYOS_SDK)")
    _add_json(p_suse)

    p_supdate = ssub.add_parser("update", help="reinstall/refresh an SDK version (force)")
    p_supdate.add_argument("target", nargs="?",
                           help="version, bundle path or URL (default: cwd lockfile or active)")
    p_supdate.add_argument("--url")
    p_supdate.add_argument("--sha256")
    p_supdate.add_argument("--channel", choices=["dev", "prod"], default="dev")
    p_supdate.add_argument("--force", action="store_true",
                           help="accepted for symmetry (update always refreshes)")
    _add_json(p_supdate)

    p_slist = ssub.add_parser("list", help="list installed SDK versions and the active one")
    _add_json(p_slist)

    # pkg package|verify|inspect
    p_pkg = sub.add_parser("pkg", help="build, verify and inspect .gpk packages")
    pkg_sub = p_pkg.add_subparsers(dest="pkg_action", required=True,
                                   parser_class=PlayOSArgumentParser)
    p_pkg_package = pkg_sub.add_parser(
        "package", help="build a deterministic .gpk from a project directory")
    p_pkg_package.add_argument("project", help="project directory")
    p_pkg_package.add_argument("output", help="output .gpk path")
    p_pkg_package.add_argument("--key", dest="key",
                               help="Ed25519 signing key (seed) file")
    _add_json(p_pkg_package)

    p_pkg_verify = pkg_sub.add_parser("verify", help="verify a .gpk package")
    p_pkg_verify.add_argument("file", help="package file")
    p_pkg_verify.add_argument("--key", dest="key",
                              help="Ed25519 public key file (default: bundled dev key)")
    p_pkg_verify.add_argument("--arch", default="x86_64",
                              help="expected target architecture (default: x86_64)")
    _add_json(p_pkg_verify)

    p_pkg_inspect = pkg_sub.add_parser("inspect", help="print package header/files")
    p_pkg_inspect.add_argument("file", help="package file")
    p_pkg_inspect.add_argument("--files", action="store_true",
                               help="print only the file list")
    _add_json(p_pkg_inspect)

    p_pkg_delta = pkg_sub.add_parser(
        "delta", help="build a deterministic signed .gpd delta between two .gpk packages")
    p_pkg_delta.add_argument("--from", dest="from_pkg", required=True,
                             help="base .gpk package")
    p_pkg_delta.add_argument("--to", dest="to_pkg", required=True,
                             help="target .gpk package")
    p_pkg_delta.add_argument("-o", "--output", required=True,
                             help="output .gpd path")
    p_pkg_delta.add_argument("--key", dest="key",
                             help="Ed25519 signing seed file (default: PLAYOS_DEV_KEY / ~/.playos/dev-key.sec)")
    _add_json(p_pkg_delta)

    p_pkg_verify_delta = pkg_sub.add_parser(
        "verify-delta", help="verify a .gpd delta package")
    p_pkg_verify_delta.add_argument("file", help="delta package (.gpd)")
    p_pkg_verify_delta.add_argument("--key", dest="key",
                                    help="Ed25519 public key file (default: bundled dev key)")
    p_pkg_verify_delta.add_argument("--base-dir", dest="base_dir",
                                    help="installed base app directory to validate/apply against")
    p_pkg_verify_delta.add_argument("--arch", default="x86_64",
                                    help="expected target architecture (default: x86_64)")
    _add_json(p_pkg_verify_delta)

    # store keygen|init|add|sign-catalog|verify|serve
    p_store = sub.add_parser("store", help="static store v1 tooling")
    store_sub = p_store.add_subparsers(dest="store_action", required=True,
                                       parser_class=PlayOSArgumentParser)
    p_skeygen = store_sub.add_parser("keygen", help="generate a store Ed25519 keypair")
    p_skeygen.add_argument("store_dir", help="store directory")
    p_skeygen.add_argument("--force", action="store_true")
    _add_json(p_skeygen)

    p_sinit = store_sub.add_parser("init", help="create a static store skeleton")
    p_sinit.add_argument("store_dir", help="store directory")
    p_sinit.add_argument("--store-id", dest="store_id", help="catalog store_id")
    _add_json(p_sinit)

    p_sadd = store_sub.add_parser("add", help="verify and add a .gpk to the catalog")
    p_sadd.add_argument("store_dir", help="store directory")
    p_sadd.add_argument("file", help="package file")
    p_sadd.add_argument("--base-url", dest="base_url",
                        help="base URL for package URLs (default: kept/default local URL)")
    p_sadd.add_argument("--key", dest="key",
                        help="package verification public key (default: dev key)")
    p_sadd.add_argument("--delta-from", dest="delta_from", action="append", default=[],
                        help="base .gpk file to generate a delta from (repeatable)")
    p_sadd.add_argument("--delta-key", dest="delta_key",
                        help="delta signing seed file (default: PLAYOS_DEV_KEY / ~/.playos/dev-key.sec)")
    p_sadd.add_argument("--no-delta", dest="no_delta", action="store_true",
                        help="do not generate delta packages")
    _add_json(p_sadd)

    p_ssign = store_sub.add_parser("sign-catalog", help="re-sign catalog.json")
    p_ssign.add_argument("store_dir", help="store directory")
    p_ssign.add_argument("--generated-at", dest="generated_at",
                         help="deterministic timestamp YYYY-MM-DDTHH:MM:SSZ")
    _add_json(p_ssign)

    p_sverify = store_sub.add_parser("verify", help="verify catalog signature and items")
    p_sverify.add_argument("store_dir", help="store directory")
    p_sverify.add_argument("--key", dest="key",
                           help="store public key file (default: store.key.pub)")
    _add_json(p_sverify)

    p_sserve = store_sub.add_parser("serve", help="serve the store over HTTP (dev/LAN)")
    p_sserve.add_argument("store_dir", help="store directory")
    p_sserve.add_argument("--host", default="0.0.0.0")
    p_sserve.add_argument("--port", type=int, default=8080)
    _add_json(p_sserve)

    # auth (Sprint 126: publisher CLI login via device authorization grant)
    p_auth = sub.add_parser("auth", help="PlayOS publisher CLI sign-in (device flow)")
    auth_sub = p_auth.add_subparsers(dest="auth_action", required=True,
                                     parser_class=PlayOSArgumentParser)
    p_auth_login = auth_sub.add_parser("login", help="sign in with your PlayOSUniverse account")
    p_auth_login.add_argument("--issuer", help="identity origin (default https://auth.playos.dev)")
    p_auth_login.add_argument("--store", help="default store URL (default https://store.playos.dev)")
    p_auth_login.add_argument("--no-browser", action="store_true",
                              help="do not try to open the verification URL in a browser")
    _add_json(p_auth_login)
    p_auth_status = auth_sub.add_parser("status", help="show cached sign-in metadata")
    _add_json(p_auth_status)
    p_auth_logout = auth_sub.add_parser("logout", help="revoke and delete the cached sign-in")
    _add_json(p_auth_logout)

    # publish
    p_publish = sub.add_parser(
        "publish", help="publish a .gpk to an API-first store URL or a v1 static store directory")
    p_publish.add_argument("file", help="package file (.gpk)")
    p_publish.add_argument("--store", required=True,
                           help="http(s) marketplace URL or local static store directory")
    p_publish.add_argument("--base-url", dest="base_url",
                           help="v1 static store: override package base URL")
    p_publish.add_argument("--key", dest="key",
                           help="v1 static store: package verification public key; hosted: delta signing seed file")
    p_publish.add_argument("--token",
                           help="hosted store: Keycloak access token (or PLAYOS_MARKETPLACE_TOKEN)")
    p_publish.add_argument("--no-publish", action="store_true",
                           help="hosted store: upload as draft without publishing")
    p_publish.add_argument("--channel", action="append", choices=["dev", "beta", "prod"],
                           help="hosted store: release channel to publish to (repeatable; default prod)")
    p_publish.add_argument("--release-notes-file", dest="release_notes_file",
                           help="hosted store: file with release notes (<=4000 bytes)")
    p_publish.add_argument("--category", action="append", default=[], dest="category",
                           help="hosted store: category slug (repeatable, max 8)")
    p_publish.add_argument("--delta-from", dest="delta_from", action="append", default=[],
                           help="base .gpk file to generate a delta from (repeatable)")
    p_publish.add_argument("--delta-key", dest="delta_key",
                           help="delta signing seed file (default: PLAYOS_DEV_KEY / ~/.playos/dev-key.sec)")
    p_publish.add_argument("--no-delta", dest="no_delta", action="store_true",
                           help="skip delta package generation/upload")
    _add_json(p_publish)

    return parser


def _sdk_root(env):
    return sdk_info.resolve_sdk_root(env)


def _templates_dir(root, env, searched_out=None):
    tdir, searched = sdk_info.resolve_templates_dir(root, env)
    if tdir is None or not tdir.is_dir():
        raise CliError(
            "templates directory not found",
            code="templates_missing", exit_code=EXIT_FAILURE,
            hint="searched: " + ", ".join(searched) +
                 "; run export-sdk.sh or set PLAYOS_TEMPLATES_DIR",
        )
    return tdir


def _max_api(root):
    major, _ = sdk_info.api_version_from_header(root)
    return major if major else 1


def cmd_templates_list(args, env):
    root, _ = _sdk_root(env)
    tdir = _templates_dir(root, env)
    items = templates.list_templates(tdir)
    payload = {"ok": True, "templates_dir": str(tdir), "templates": items}
    if args.as_json:
        _json_out(payload)
    else:
        for t in items:
            variants = ",".join(t["variants"]) or "-"
            profiles = ",".join(t["profiles"])
            print(f"{t['id']:<12} {t['title']:<12} variants={variants:<12} "
                  f"profiles={profiles}")
            print(f"  {t['description']}")
    return EXIT_OK


def cmd_sdk_info(args, env):
    root, source = _sdk_root(env)
    payload = sdk_info.collect_sdk_info(root, root_source=source)
    if args.as_json:
        _json_out(payload)
    else:
        for key in ("cli_version", "sdk_root", "sdk_root_source", "sdk_exported",
                    "api_version", "api_version_minor", "libplayos_version",
                    "templates_dir", "templates", "manifest_path",
                    "manifest_valid"):
            print(f"{key}: {payload.get(key)}")
        manifest = payload.get("manifest")
        if isinstance(manifest, dict):
            fws = ",".join(manifest.get("frameworks", [])) or "-"
            print(f"manifest: sdk {manifest.get('sdk_version')} "
                  f"image {manifest.get('image_version')} "
                  f"channel {manifest.get('image_channel')} "
                  f"api {manifest.get('playos_api_version')}."
                  f"{manifest.get('playos_api_version_minor')} "
                  f"frameworks {fws} templates "
                  f"{len(manifest.get('templates', []))}")
    return EXIT_OK


def cmd_sdk(args, env):
    action = getattr(args, "sdk_action", "info")
    if action == "info":
        return cmd_sdk_info(args, env)
    if action == "fetch-emulator":
        payload = emulator.fetch_emulator(
            args.source, args.sha256, version=args.version, force=args.force,
            env=env)
        if args.as_json:
            _json_out(payload)
        else:
            state = "cached" if payload["cached"] else "fetched"
            print(f"emulator payload {state}: {payload['cache_dir']} "
                  f"(version {payload['version']})")
            print(f"runner: {payload['runner']}")
        return EXIT_OK
    if action == "install":
        payload = sdk_manager.install(
            args.target, url=args.url, sha256=args.sha256,
            channel=args.channel, force=args.force, env=env)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"sdk {payload['status']}: {payload['version']} -> "
                  f"{payload['sdk_root']}")
        return EXIT_OK
    if action == "use":
        if args.unset and args.version:
            raise CliError("pass a version or --unset, not both",
                           code="usage", exit_code=EXIT_USAGE)
        if not args.unset and not args.version:
            raise CliError("sdk use needs a version or --unset",
                           code="usage", exit_code=EXIT_USAGE)
        payload = sdk_manager.use(args.version, unset=args.unset, env=env)
        if args.as_json:
            _json_out(payload)
        elif args.unset:
            print("sdk active selection cleared")
        else:
            print(f"active SDK: {payload['active']} ({payload['sdk_root']})")
        return EXIT_OK
    if action == "update":
        payload = sdk_manager.update(
            args.target, url=args.url, sha256=args.sha256,
            channel=args.channel, force=args.force, env=env)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"sdk update: {payload['version']} -> {payload['sdk_root']} "
                  f"(sha256 {payload['sha256'][:12]}...)")
        return EXIT_OK
    if action == "list":
        payload = sdk_manager.sdk_list(env=env)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"cache: {payload['cache_dir']}  active: "
                  f"{payload.get('current') or '-'}")
            for item in payload.get("sdks", []):
                mark = "*" if item.get("active") else " "
                print(f" {mark} {item['version']:<16} "
                      f"{'ok' if item.get('valid') else 'invalid'}  "
                      f"{item.get('sha256', '')[:12]}")
        return EXIT_OK
    raise CliError(f"unknown sdk action: {action}", code="usage",
                   exit_code=EXIT_USAGE)


def cmd_doctor(args, env):
    payload = doctor.run(env=env, verify_checksums=args.verify_checksums,
                         project=getattr(args, "project", None))
    if args.as_json:
        _json_out(payload)
    else:
        for c in payload["checks"]:
            state = "ok  " if c["ok"] else "FAIL"
            req = "required" if c["required"] else "optional"
            print(f"[{state}] {c['name']:<28} ({req}) {c['detail']}")
        print("doctor:", "ok" if payload["ok"] else "failed")
    return EXIT_OK if payload["ok"] else EXIT_FAILURE


def cmd_new(args, env):
    root, _ = _sdk_root(env)
    tdir = _templates_dir(root, env)
    payload = project_agents.create_project(
        args.template, args.dir, project_id=args.project_id, name=args.name,
        version=args.version, description=args.description, force=args.force,
        recipe=args.recipe,
        templates_dir=tdir, sdk_root=root, env=env,
        max_api_version=_max_api(root),
    )
    if args.as_json:
        _json_out(payload)
    else:
        print(f"created {payload['template']} project at {payload['project_dir']} "
              f"(id {payload['manifest_id']})")
        print(f"lock: {payload['lock_path']}")
        if payload.get("recipe"):
            print(f"recipe: {payload['recipe']} -> {payload['recipe_path']}")
        if payload.get("agents_md"):
            state = "written" if payload.get("agents_md_written") else "kept"
            print(f"agents: {payload['agents_md']} ({state})")
        print("next:")
        for cmd in payload["next_commands"]:
            print(f"  {cmd}")
    return EXIT_OK


def cmd_validate(args, env):
    root, _ = _sdk_root(env)
    payload = manifest.validate_project(args.dir, installed=args.installed,
                                        max_api_version=_max_api(root))
    try:
        lock_res = lock.check_project(args.dir, sdk_root=root, env=env)
    except CliError as exc:
        if exc.code == "project_missing":
            lock_res = None
        else:
            raise
    if lock_res is not None:
        payload["warnings"] = list(lock_res.get("warnings") or [])
        payload["lock"] = {
            "path": lock_res.get("lock_path"),
            "status": lock_res.get("status"),
            "present": bool(lock_res.get("lock")),
        }
        if lock_res.get("errors"):
            payload["errors"] = list(payload.get("errors") or []) + lock_res["errors"]
            payload["ok"] = False
    else:
        payload.setdefault("warnings", [])
    if args.as_json:
        _json_out(payload)
    elif payload["ok"]:
        print(f"manifest ok: {payload['manifest_path']}")
    else:
        for e in payload["errors"]:
            field = f" [{e['field']}]" if e.get("field") else ""
            label = ("lock invalid"
                     if str(e.get("code", "")).startswith("lock_")
                     else "manifest invalid")
            print(f"{label}{field}: {e['message']}", file=sys.stderr)
    if not args.as_json:
        for warning in payload.get("warnings") or []:
            print(f"warning: {warning}", file=sys.stderr)
    return EXIT_OK if payload["ok"] else EXIT_FAILURE


def _emit_check_human(report):
    for item in report.get("checks", []):
        status = item.get("status", "")
        msg = item.get("message", "")
        print(f"[{status:<6}] {item.get('id', '?'):<24} {msg}")
    print("check:", "ok" if report.get("ok") else "failed")
    if report.get("warnings"):
        print(f"warnings: {len(report['warnings'])}")
    if report.get("parked"):
        print(f"parked: {len(report['parked'])}")


def _write_report_arg(path, report, json_mode):
    if not path:
        return
    text = check.write_report(path, report)
    if text is not None and not json_mode:
        sys.stdout.write(text)


def cmd_check(args, env):
    report = check.run_check(args.dir, env=env)
    _write_report_arg(args.report, report, args.as_json)
    if args.as_json:
        _json_out(report)
    else:
        _emit_check_human(report)
    return EXIT_OK if report["ok"] else EXIT_FAILURE


def _emit_asset_human(report):
    summary = report.get("summary", {})
    print(f"asset check: {'ok' if report.get('ok') else 'failed'} "
          f"({summary.get('files_scanned', 0)} file(s), "
          f"{summary.get('errors', 0)} error(s), "
          f"{summary.get('warnings', 0)} warning(s))")
    for item in report.get("findings", []):
        print(f"  {item.get('severity')}: {item.get('path')}: {item.get('id')}: "
              f"{item.get('message')}")
        if item.get("hint"):
            print(f"    hint: {item['hint']}")


def cmd_asset_generate(args, env):
    payload = assetgen.generate_asset(args.kind, args.seed, args.out, env=env)
    if args.as_json:
        _json_out(payload)
    else:
        print(f"generated {payload['kind']} seed {payload['seed']}: {payload['path']} "
              f"({payload['bytes']} bytes, {payload['format']}, sha256 {payload['sha256'][:12]}…)")
    return EXIT_OK


def cmd_asset_check(args, env):
    if getattr(args, "asset_action", None) != "check":
        raise CliError(f"unknown asset action: {args.asset_action}", code="usage",
                       exit_code=EXIT_USAGE)
    report = asset.run_asset_check(args.dir, env=env)
    if args.report:
        text = asset.write_report(args.report, report)
        if text is not None and not args.as_json:
            # `--report -` is the report output itself (one JSON document).
            sys.stdout.write(text)
            return EXIT_OK if report["ok"] else EXIT_FAILURE
    if args.as_json:
        _json_out(report)
    else:
        _emit_asset_human(report)
    return EXIT_OK if report["ok"] else EXIT_FAILURE


def cmd_context(args, env):
    fmt = "json" if args.as_json else (args.format or "markdown")
    payload = context.build_context(env, template=args.template)
    if fmt == "json":
        _json_out(payload)
    else:
        sys.stdout.write(context.render_markdown(payload))
    return EXIT_OK


def cmd_explain(args, env):
    del env
    entry = codes.explain(args.code)
    if entry is None:
        raise CliError(
            f"unknown code: {args.code}", code="unknown_code", exit_code=EXIT_USAGE,
            hint="run `playos context --json` to list documented codes",
        )
    if args.as_json:
        _json_out(entry)
    else:
        print(f"{entry['code']} [{entry['kind']}]")
        print(f"summary: {entry['summary']}")
        if entry.get("hint"):
            print(f"hint: {entry['hint']}")
        print(f"doc: {entry['doc']}")
        if entry.get("cli_commands"):
            print("commands: " + ", ".join(entry["cli_commands"]))
    return EXIT_OK


def cmd_mcp(args, env):
    del args
    return mcp_mod.serve(env)


def cmd_ci(args, env):
    action = args.ci_action
    if action != "init":
        raise CliError(f"unknown ci action: {action}", code="usage",
                       exit_code=EXIT_USAGE)
    root, _ = _sdk_root(env)
    payload = ci_init.init_ci(
        args.dir, provider=args.provider, sdk_version=args.sdk_version,
        force=args.force, sdk_root=root, env=env,
    )
    if args.as_json:
        _json_out(payload)
    else:
        print(f"ci workflow {payload['status']}: {payload['path']} "
              f"(sdk {payload['sdk_version']})")
    return EXIT_OK


def _emit_build(payload, json_mode):
    if json_mode:
        _json_out(payload)
    else:
        print(f"built {payload['profile']} artifact: {payload['artifact']} "
              f"(abi={payload['abi']})")
        print(f"build_dir: {payload['build_dir']}")
        if payload.get("variant"):
            print(f"variant: {payload['variant']}")
        if payload.get("warnings"):
            print(f"warnings: {len(payload['warnings'])}")


def cmd_build(args, env):
    payload = build.run_build(
        args.dir, args.profile, variant=args.variant, build_dir=args.build_dir,
        extra_args=args.extra, env=env,
    )
    _emit_build(payload, args.as_json)
    return EXIT_OK


def cmd_run(args, env):
    profile = args.profile
    if profile not in ("desktop", "emulator", "device", "session"):
        raise CliError(f"unknown run profile: {profile}", code="invalid_profile",
                       exit_code=EXIT_USAGE,
                       hint="profiles: desktop, emulator, device, session")
    build_first = not args.no_build
    if profile == "session":
        timeout = None
        if args.timeout is not None:
            try:
                timeout = float(args.timeout)
            except ValueError:
                raise CliError("--timeout must be seconds", code="usage",
                               exit_code=EXIT_USAGE)
        payload = session_mod.run_session(
            args.dir, build_first=build_first, variant=args.variant,
            build_dir=args.build_dir, extra_args=args.extra, env=env,
            timeout=timeout, launch=True, json_mode=args.as_json,
        )
        if args.as_json:
            _json_out(payload)
        else:
            print(f"ran session: {payload.get('game_id')} "
                  f"(root {payload['session_root']})")
        return EXIT_OK if payload.get("ok") else EXIT_FAILURE
    if profile == "device":
        timeout = 10.0
        if args.timeout is not None:
            try:
                timeout = float(args.timeout)
            except ValueError:
                raise CliError("--timeout must be seconds", code="usage",
                               exit_code=EXIT_USAGE)
        payload = deploy.run_device(
            args.dir, timeout=timeout, lines=args.lines,
            build_first=build_first, variant=args.variant,
            build_dir=args.build_dir, replace_running=args.replace_running,
            env=env, json_mode=args.as_json,
            device_kwargs=_device_kwargs(args),
        )
        if args.as_json:
            _json_out(payload)
        else:
            print(f"ran device: {payload['id']} "
                  f"(deployed {payload['deployed'].get('path')})")
        return EXIT_OK
    if profile == "desktop":
        payload = run.run_desktop(
            args.dir, build_first=build_first, variant=args.variant,
            build_dir=args.build_dir, extra_args=args.extra, env=env,
            json_mode=args.as_json,
        )
    else:
        runner_args = []
        if args.timeout:
            runner_args.append(f"--timeout={args.timeout}")
        if args.display:
            runner_args.append(f"--display={args.display}")
        if args.gamepad:
            runner_args.append(f"--gamepad={args.gamepad}")
        if args.keep:
            runner_args.append("--keep")
        runner_args += list(args.extra)
        payload = run.run_emulator(
            args.dir, build_first=build_first, variant=args.variant,
            build_dir=args.build_dir, runner_args=runner_args, env=env,
            json_mode=args.as_json,
        )
    if args.as_json:
        _json_out(payload)
    else:
        print(f"ran {payload['profile']}: {payload['artifact']} "
              f"(exit {payload['exit_code']})")
    return EXIT_OK


def cmd_session(args, env):
    timeout = None
    if args.timeout is not None:
        try:
            timeout = float(args.timeout)
        except ValueError:
            raise CliError("--timeout must be seconds", code="usage",
                           exit_code=EXIT_USAGE)
    build_first = bool(args.dir) and not args.no_build
    payload = session_mod.run_session(
        args.dir, build_first=build_first, variant=args.variant,
        build_dir=args.build_dir, extra_args=args.extra, env=env,
        timeout=timeout, size=args.size, no_overlay=args.no_overlay,
        overlay=args.overlay, launch=args.launch or bool(args.dir) and args.launch,
        screenshot=args.screenshot, screenshot_timeout=args.screenshot_timeout,
        json_mode=args.as_json,
    )
    if args.as_json:
        _json_out(payload)
    else:
        print(f"playos session: root {payload['session_root']} "
              f"display {payload['display']} size {payload['size']}"
              + (f" game {payload['game_id']}" if payload.get("game_id") else ""))
        if payload.get("launched"):
            print("launched: yes")
        shot = payload.get("screenshot")
        if isinstance(shot, dict):
            print(f"screenshot: {shot.get('path')} ({shot.get('width')}x"
                  f"{shot.get('height')}, {shot.get('bytes')} bytes)")
    return EXIT_OK if payload.get("ok") else EXIT_FAILURE


def cmd_deploy(args, env):
    payload = deploy.deploy(
        args.input, replace_running=args.replace_running,
        build_first=not args.no_build, variant=args.variant,
        build_dir=args.build_dir, key=args.key, env=env,
        device_kwargs=_device_kwargs(args),
    )
    if args.as_json:
        _json_out(payload)
    else:
        replaced = ""
        if payload.get("replaced"):
            replaced = f" (replaced {payload.get('previous_version')})"
        print(f"deployed {payload['id']} {payload.get('version')} -> "
              f"{payload.get('path')} ({payload.get('files')} files, "
              f"{payload.get('bytes')} bytes){replaced}")
    return EXIT_OK


def cmd_logs(args, env):
    profile = getattr(args, "profile", "device") or "device"
    if profile != "device":
        raise CliError(f"unknown logs profile: {profile}",
                       code="invalid_profile", exit_code=EXIT_USAGE,
                       hint="profiles: device")
    payload = deploy.logs(
        args.id, follow=args.follow, lines=args.lines, level=args.level,
        grep=args.grep, since_boot=args.since_boot, json_mode=args.as_json,
        env=env, device_kwargs=_device_kwargs(args),
    )
    if args.as_json:
        _json_out(payload)
    elif not args.follow:
        for line in payload.get("lines", []):
            print(line)
    return EXIT_OK


def cmd_dev(args, env):
    root, _ = _sdk_root(env)
    payload = workbench.run_dev(
        args.dir, profile=args.profile, variant=args.variant,
        build_dir=args.build_dir, debounce_ms=args.debounce_ms,
        once=args.once, max_builds=args.max_builds,
        replace_running=args.replace_running, sdk_root=root, env=env,
        device_kwargs=_device_kwargs(args), json_mode=args.as_json,
    )
    if args.as_json:
        _json_out(payload)
    else:
        print(f"dev {payload['profile']}: {payload['builds']} build(s), "
              f"ok={'yes' if payload['ok'] else 'no'} ({payload['stopped']})",
              file=sys.stderr)
    return EXIT_OK if payload["ok"] else EXIT_FAILURE


def cmd_profile(args, env):
    payload = workbench.device_profile(
        seconds=args.seconds, targets=args.targets, label=args.label,
        out_json=args.out_json, out_csv=args.out_csv, env=env,
        device_kwargs=_device_kwargs(args),
    )
    if args.as_json:
        _json_out(payload)
    else:
        print(f"profile {payload.get('report_id', '?')} "
              f"({payload.get('duration_ms', 0)} ms)")
        if payload.get("path"):
            print(f"report: {payload['path']}")
        if payload.get("csv_path"):
            print(f"csv: {payload['csv_path']}")
        if payload.get("downloaded_json"):
            print(f"downloaded_json: {payload['downloaded_json']}")
        if payload.get("downloaded_csv"):
            print(f"downloaded_csv: {payload['downloaded_csv']}")
    return EXIT_OK


def cmd_bench(args, env):
    payload = workbench.device_bench(
        duration_ms=args.duration_ms, target=args.target, env=env,
        device_kwargs=_device_kwargs(args),
    )
    if args.as_json:
        _json_out(payload)
    else:
        def fmt(value, pattern="%.1f"):
            return (pattern % value) if isinstance(value, (int, float)) else "-"
        print(f"bench {payload.get('target', 'shell')}: "
              f"fps_avg={fmt(payload.get('fps_avg'))} "
              f"p95={fmt(payload.get('frame_ms_p95'))} "
              f"source={payload.get('source', '-')}")
    return EXIT_OK


def cmd_crash(args, env):
    payload = workbench.device_crashes(
        lines=args.lines, env=env, device_kwargs=_device_kwargs(args),
    )
    if args.as_json:
        _json_out(payload)
    else:
        dmesg = payload.get("dmesg") or []
        cores = payload.get("coredumps") or []
        context = payload.get("context") or {}
        print(f"crash: dmesg_lines={len(dmesg)} "
              f"dmesg_available={str(payload.get('dmesg_available')).lower()} "
              f"coredumps={len(cores)} "
              f"context=" + ",".join(
                  f"{k}:{len(v) if isinstance(v, list) else 0}"
                  for k, v in sorted(context.items())))
    return EXIT_OK


def cmd_lock(args, env):
    action = getattr(args, "lock_action", None)
    if action != "update":
        raise CliError(f"unknown lock action: {action}", code="usage",
                       exit_code=EXIT_USAGE)
    root, _ = _sdk_root(env)
    payload = lock.write_lock(args.dir, sdk_root=root, env=env,
                              sdk_sha256=args.sdk_sha256)
    if args.as_json:
        _json_out(payload)
    else:
        state = "updated" if payload["changed"] else "unchanged"
        lk = payload["lock"]
        print(f"lock {state}: {payload['lock_path']} "
              f"(sdk {lk.get('sdk_version')}, api "
              f"{lk.get('playos_api_version')}.{lk.get('playos_api_version_minor')})")
    return EXIT_OK


def _host_runtime_check(project, result, timeout):
    """Bounded desktop startup probe for the playos test --runtime tier."""
    if not result or not result.get("ok"):
        return {"id": "host.runtime", "severity": "warning", "status": "parked",
                "message": "desktop build unavailable; host runtime probe skipped"}
    artifact = result.get("artifact")
    if not artifact or not os.path.isfile(artifact):
        return {"id": "host.runtime", "severity": "warning", "status": "parked",
                "message": "desktop artifact missing; host runtime probe skipped"}
    env = os.environ.copy()
    env.setdefault("PLAYOS_BACKEND", "stub")
    cmd = [artifact]
    if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
        xvfb = shutil.which("xvfb-run")
        if not xvfb:
            return {"id": "host.runtime", "severity": "warning", "status": "parked",
                    "message": "no display or xvfb-run available for host runtime probe"}
        cmd = [xvfb, "-a", artifact]
    try:
        proc = subprocess.run(cmd, cwd=str(project), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, timeout=float(timeout))
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        tail = out.splitlines()[-10:]
        return {"id": "host.runtime", "severity": "error", "status": "pass",
                "message": f"ran for {timeout:.1f}s without crash (timeout)",
                "evidence": {"artifact": artifact, "exit": "timeout",
                             "log_tail": tail}}
    except OSError as exc:
        return {"id": "host.runtime", "severity": "error", "status": "fail",
                "message": f"could not start desktop artifact: {exc}",
                "evidence": {"artifact": artifact}}
    out = proc.stdout or ""
    tail = out.splitlines()[-10:]
    if (proc.returncode != 0 and not env.get("WAYLAND_DISPLAY")
            and "wayland not available" in out.lower()):
        return {"id": "host.runtime", "severity": "warning", "status": "parked",
                "message": "desktop artifact requires a Wayland session (set WAYLAND_DISPLAY); host runtime probe skipped",
                "evidence": {"artifact": artifact, "exit": proc.returncode,
                             "log_tail": tail}}
    if proc.returncode == 0:
        return {"id": "host.runtime", "severity": "error", "status": "pass",
                "message": "desktop artifact exited cleanly",
                "evidence": {"artifact": artifact, "exit": 0, "log_tail": tail}}
    if proc.returncode < 0:
        msg = f"desktop artifact terminated by signal {-proc.returncode}"
    else:
        msg = f"desktop artifact exited with code {proc.returncode}"
    return {"id": "host.runtime", "severity": "error", "status": "fail",
            "message": msg,
            "evidence": {"artifact": artifact, "exit": proc.returncode,
                         "log_tail": tail}}


def cmd_test(args, env):
    root, _ = _sdk_root(env)
    project = Path(args.dir).expanduser()
    report = check.run_check(project, sdk_root=root, env=env)
    project_root = Path(report["project"]["root"])
    lock_res = lock.check_project(project_root, sdk_root=root, env=env)
    if lock_res.get("errors"):
        first = lock_res["errors"][0]
        raise CliError(
            f"project lockfile is incompatible with the active SDK: "
            f"{first.get('message', 'lock check failed')}",
            code=first.get("code", "lock_invalid"), exit_code=EXIT_FAILURE,
            hint=first.get("hint") or "run 'playos lock update'",
            extra={"errors": lock_res["errors"],
                   "lock_path": lock_res.get("lock_path")},
        )
    if lock_res.get("warnings"):
        report["warnings"] = list(report.get("warnings") or []) + lock_res["warnings"]
    report["lock"] = {
        "path": lock_res.get("lock_path"),
        "status": lock_res.get("status"),
        "present": bool(lock_res.get("lock")),
    }
    val_manifest, _ = manifest.read_manifest(project_root / "manifest.json")
    manifest_summary = None
    if isinstance(val_manifest, dict):
        manifest_summary = {k: val_manifest.get(k) for k in
                            ("id", "name", "version", "api_version",
                             "architecture", "graphics")}

    if args.acceptance:
        acc = acceptance_mod.run_acceptance(
            project_root, sdk_root=root, env=env, static_report=report,
            timeout=args.acceptance_timeout, screenshot=args.screenshot,
            screenshot_dir=args.screenshot_dir,
            require_session=args.require_session, keep=args.keep,
            report_path=args.report)
        checks = list(report["checks"])
        profiles = []
        results = []
        profile_entries = []
        ok_build = True
        if args.profiles:
            requested = []
            for p in args.profiles:
                if p not in requested:
                    requested.append(p)
            profiles = requested
            for profile in profiles:
                try:
                    res = build.run_build(project_root, profile,
                                          variant=getattr(args, "variant", None),
                                          extra_args=getattr(args, "extra", []),
                                          env=env)
                    size = os.path.getsize(res["artifact"])
                    results.append({"profile": profile, "ok": True,
                                    "artifact": res["artifact"], "abi": res["abi"],
                                    "build_dir": res["build_dir"], "size": size})
                    profile_entries.append({
                        "profile": profile, "status": "pass",
                        "artifact": res["artifact"], "abi": res["abi"],
                        "size": size, "build_dir": res["build_dir"]})
                    checks.append({
                        "id": f"build.{profile}", "severity": "error",
                        "status": "pass",
                        "message": f"{profile} build succeeded ({res['abi']}, {size} bytes)",
                        "evidence": {"artifact": res["artifact"], "abi": res["abi"],
                                     "size": size, "build_dir": res["build_dir"]}})
                except CliError as exc:
                    ok_build = False
                    results.append({"profile": profile, "ok": False,
                                    "error": exc.to_dict()})
                    profile_entries.append({"profile": profile, "status": "fail",
                                            "error": exc.to_dict()})
                    checks.append({
                        "id": f"build.{profile}", "severity": "error",
                        "status": "fail", "message": exc.message,
                        "evidence": exc.to_dict()})
        tier = acceptance_mod.acceptance_tier(acc)
        static_status = "pass" if report["ok"] else "fail"
        build_status = ("pass" if ok_build and bool(profiles)
                        else ("skip" if not profiles else "fail"))
        overall_ok = bool(acc.get("ok")) and ok_build and all(
            r.get("ok") for r in results) and report["ok"]
        warnings = list(report.get("warnings") or []) + list(acc.get("warnings") or [])
        parked = list(report.get("parked") or []) + list(acc.get("parked") or [])
        payload = dict(report)
        payload.update({
            "ok": overall_ok,
            "command": "test",
            "manifest": manifest_summary,
            "profiles_tested": profiles,
            "results": results,
            "profiles": profile_entries,
            "checks": checks,
            "acceptance": acc,
            "tiers": {
                "static": static_status,
                "build": build_status,
                "host": "parked",
                "device": "parked",
                "acceptance": tier,
            },
            "warnings": warnings,
            "parked": parked,
        })
        _write_report_arg(args.report, payload, args.as_json)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"acceptance: {tier} (ok={acc.get('ok')} completed={acc.get('completed')})")
            for step in acc.get("steps", []):
                print(f"  {step['id']}: {step['status']} - {step['message']}")
        return EXIT_OK if overall_ok else EXIT_FAILURE

    checks = list(report["checks"])
    profiles = []
    results = []
    profile_entries = []
    ok_build = True

    def finish():
        warnings = [f"{c['id']}: {c['message']}" for c in checks
                    if c.get("status") == "warn"]
        parked = [f"{c['id']}: {c['message']}" for c in checks
                  if c.get("status") == "parked"]
        static_failed = any(
            c.get("severity") == "error" and c.get("status") == "fail"
            for c in report["checks"])
        build_ok = ok_build and bool(profiles)
        host_status = next((c.get("status", "parked") for c in checks
                            if c.get("id") == "host.runtime"), "parked")
        device_status = next((c.get("status", "parked") for c in checks
                              if c.get("id") == "device.lifecycle"), "parked")
        ok_all = (not static_failed and ok_build and
                  all(r.get("ok") for r in results) and
                  len(results) == len(profiles) and
                  host_status != "fail" and device_status != "fail")
        payload = dict(report)
        payload.update({
            "ok": ok_all,
            "command": "test",
            "manifest": manifest_summary,
            "profiles_tested": profiles,
            "results": results,
            "profiles": profile_entries,
            "checks": checks,
            "tiers": {
                "static": "pass" if not static_failed else "fail",
                "build": "pass" if build_ok else ("fail" if profiles else "skip"),
                "host": host_status if host_status != "skip" else "parked",
                "device": device_status,
            },
            "warnings": warnings,
            "parked": parked,
        })
        _write_report_arg(args.report, payload, args.as_json)
        if args.as_json:
            _json_out(payload)
        else:
            if manifest_summary is not None:
                print(f"manifest ok: {project_root / 'manifest.json'}")
            for r in results:
                if r.get("ok"):
                    print(f"build {r['profile']}: ok ({r['artifact']}, "
                          f"abi={r.get('abi')})")
                else:
                    err = r.get("error", {})
                    print(f"build {r['profile']}: FAIL ({err.get('message', 'error')})",
                          file=sys.stderr)
            _emit_check_human(payload)
        return EXIT_OK if ok_all else EXIT_FAILURE

    if not report["ok"]:
        # Manifest/static failures: do not build; keep a valid report payload.
        checks.append({"id": "build.system", "severity": "error",
                       "status": "skip",
                       "message": "skipped: static checks failed"})
        checks.append({"id": "host.runtime", "severity": "warning",
                       "status": "parked",
                       "message": "skipped: static checks failed"})
        checks.append({"id": "device.lifecycle", "severity": "warning",
                       "status": "parked",
                       "message": "device lifecycle checks require an explicit dev-device run"})
        return finish()

    try:
        build_system = build.detect_build_system(project_root)
    except CliError as exc:
        checks.append({"id": "build.system", "severity": "error",
                       "status": "fail", "message": exc.message,
                       "evidence": exc.to_dict()})
        checks.append({"id": "host.runtime", "severity": "warning",
                       "status": "parked",
                       "message": "skipped: no build system"})
        checks.append({"id": "device.lifecycle", "severity": "warning",
                       "status": "parked",
                       "message": "device lifecycle checks require an explicit dev-device run"})
        ok_build = False
        return finish()

    if args.profiles:
        requested = []
        for p in args.profiles:
            if p not in requested:
                requested.append(p)
        profiles = requested
    else:
        profiles = ["device", "desktop"]

    for profile in profiles:
        try:
            res = build.run_build(project_root, profile, variant=args.variant,
                                  extra_args=getattr(args, "extra", []), env=env)
            size = os.path.getsize(res["artifact"])
            results.append({"profile": profile, "ok": True,
                            "artifact": res["artifact"], "abi": res["abi"],
                            "build_dir": res["build_dir"], "size": size})
            profile_entries.append({
                "profile": profile, "status": "pass",
                "artifact": res["artifact"], "abi": res["abi"],
                "size": size, "build_dir": res["build_dir"],
            })
            checks.append({
                "id": f"build.{profile}", "severity": "error", "status": "pass",
                "message": f"{profile} build succeeded ({res['abi']}, {size} bytes)",
                "evidence": {"artifact": res["artifact"], "abi": res["abi"],
                             "size": size, "build_dir": res["build_dir"]},
            })
        except CliError as exc:
            ok_build = False
            results.append({"profile": profile, "ok": False,
                            "error": exc.to_dict()})
            profile_entries.append({
                "profile": profile, "status": "fail",
                "error": exc.to_dict(),
            })
            checks.append({
                "id": f"build.{profile}", "severity": "error", "status": "fail",
                "message": exc.message, "evidence": exc.to_dict(),
            })

    desktop_result = next((r for r in results if r["profile"] == "desktop"), None)
    if args.runtime:
        host_check = _host_runtime_check(project_root, desktop_result,
                                         max(0.5, float(args.runtime_timeout)))
    else:
        host_check = {"id": "host.runtime", "severity": "warning",
                      "status": "parked",
                      "message": "runtime probe not requested (pass --runtime)"}
    checks.append(host_check)
    checks.append({"id": "device.lifecycle", "severity": "warning",
                   "status": "parked",
                   "message": "device lifecycle/sandbox checks require an explicit dev-device deploy/run"})
    return finish()

def cmd_pkg(args, env):
    action = args.pkg_action
    if action == "package":
        payload = package.package_project(args.project, args.output,
                                          key=args.key, env=env)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"built {payload['output']}")
            print(f"app: {payload['app_id']} {payload['version']} "
                  f"files={payload['files']} size={payload['size']} "
                  f"sha256={payload['sha256']}")
            print(f"merkle_root: {payload['merkle_root']}")
            print(f"signing key: {payload['signing_key']} "
                  f"(public {payload['public_key_b64']})")
        return EXIT_OK
    if action == "verify":
        payload = package.verify_package(args.file, key=args.key,
                                         expected_arch=args.arch, env=env)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"gpk: {payload['app_id']} {payload['version']} "
                  f"format=gpk-1  files={payload['files']}  size={payload['size']}")
            for check in payload["checks"]:
                detail = f" ({check['detail']})" if check.get("detail") else ""
                print(f"  {check['name']}  OK{detail}")
        return EXIT_OK
    if action == "inspect":
        payload = package.inspect_package(args.file)
        if args.as_json:
            _json_out(payload)
        elif args.files:
            for entry in payload["files"]:
                print(entry["path"])
        else:
            print(json.dumps(payload["header"], indent=2, sort_keys=True))
            print("\nfiles:")
            for entry in payload["files"]:
                print(f"  {entry['size']:>12}  {entry['sha256']}  {entry['path']}")
        return EXIT_OK
    if action == "delta":
        payload = delta.generate_delta(args.from_pkg, args.to_pkg, args.output,
                                       key=args.key, env=env)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"delta {payload['from_version']} -> {payload['to_version']}: "
                  f"{payload['output']} ({payload['size']} bytes, "
                  f"{payload['ops']} ops, savings {payload['savings_percent']}%)")
            print(f"sha256: {payload['sha256']}")
            print(f"signing key: {payload['signing_key']} "
                  f"(public {payload['public_key_b64']})")
        return EXIT_OK
    if action == "verify-delta":
        payload = delta.verify_delta(args.file, key=args.key,
                                     base_dir=args.base_dir,
                                     expected_arch=args.arch, env=env)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"gpd: {payload['app_id']} {payload['from_version']} -> "
                  f"{payload['to_version']} format=gpd-1 files={payload['files']} "
                  f"size={payload['size']}")
            for check in payload["checks"]:
                detail = f" ({check['detail']})" if check.get("detail") else ""
                print(f"  {check['name']}  OK{detail}")
        return EXIT_OK
    raise CliError(f"unknown pkg action: {action}", code="usage",
                   exit_code=EXIT_USAGE)


def cmd_store(args, env):
    action = args.store_action
    if action == "keygen":
        payload = store.store_keygen(args.store_dir, force=args.force)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"store key generated in {payload['store_dir']}")
            print(f"public_key: {payload['public_key_b64']}")
        return EXIT_OK
    if action == "init":
        payload = store.store_init(args.store_dir, store_id=args.store_id, env=env)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"initialized store {payload['store_dir']} "
                  f"(store_id={payload['store_id']})")
            print(f"public_key: {payload['public_key_b64']}")
        return EXIT_OK
    if action == "add":
        payload = store.store_add(args.store_dir, args.file, base_url=args.base_url,
                                  package_key=args.key, env=env,
                                  delta_from=args.delta_from,
                                  delta_key=args.delta_key,
                                  no_delta=args.no_delta)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"added {payload['filename']} ({payload['app_id']} "
                  f"{payload['version']})")
            print(f"catalog generated_at: {payload['generated_at']}")
            print(f"public_key: {payload['public_key_b64']}")
        return EXIT_OK
    if action == "sign-catalog":
        payload = store.store_sign_catalog(args.store_dir,
                                           generated_at=args.generated_at, env=env)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"signed catalog {payload['store_dir']} "
                  f"generated_at={payload['generated_at']} items={payload['items']}")
            print(f"public_key: {payload['public_key_b64']}")
        return EXIT_OK
    if action == "verify":
        payload = store.store_verify(args.store_dir, key=args.key)
        if args.as_json:
            _json_out(payload)
        else:
            print(f"store: {payload['store_id']}  items={payload['items']}  "
                  f"key={payload['key']}")
            for check in payload["checks"]:
                detail = f" ({check['detail']})" if check.get("detail") else ""
                print(f"  {check['name']}  OK{detail}")
        return EXIT_OK
    if action == "serve":
        store.store_serve(args.store_dir, host=args.host, port=args.port,
                          json_mode=args.as_json)
        return EXIT_OK
    raise CliError(f"unknown store action: {action}", code="usage",
                   exit_code=EXIT_USAGE)


def cmd_auth(args, env):
    action = args.auth_action
    if action == "login":
        result = auth.login(env, issuer=args.issuer, store=args.store,
                            no_browser=args.no_browser, out=sys.stderr)
        if args.as_json:
            _json_out(result)
        else:
            who = result.get("username") or result.get("subject") or "PlayOSUniverse account"
            print(f"signed in as {who} ({result['issuer']})")
            print(f"cache: {result['cache_path']} (mode ok: {result['cache_mode_ok']})")
            print(f"default store: {result['default_store']}")
        return EXIT_OK
    if action == "status":
        result = auth.status(env)
        if args.as_json:
            _json_out(result)
        else:
            who = result.get("username") or result.get("subject") or "(account)"
            print(f"signed in as {who} ({result['issuer']})")
            print(f"expires in: {result.get('expires_in', 0)}s; default store: {result['default_store']}")
            print(f"cache: {result['cache_path']} (mode ok: {result['cache_mode_ok']})")
        return EXIT_OK
    if action == "logout":
        result = auth.logout(env)
        if args.as_json:
            _json_out(result)
        else:
            print("signed out" + (" (refresh token revoked)" if result.get("revoked") else ""))
        return EXIT_OK
    raise CliError(f"unknown auth action: {action}", code="usage", exit_code=EXIT_USAGE)


def _read_release_notes(path, env):
    p = Path(path).expanduser()
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise CliError(f"cannot read release notes {p}: {exc}", code="file_not_found",
                       exit_code=EXIT_FAILURE)
    if len(raw) > 4000:
        raise CliError("release notes file exceeds 4000 bytes", code="invalid_metadata",
                       exit_code=EXIT_FAILURE)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CliError("release notes file is not valid UTF-8", code="invalid_metadata",
                       exit_code=EXIT_FAILURE)
    for ch in text:
        if ch in ("\n", "\t"):
            continue
        if ord(ch) < 0x20 or ord(ch) == 0x7f:
            raise CliError("release notes contain control characters", code="invalid_metadata",
                           exit_code=EXIT_FAILURE)
    return text.strip()


def _validate_categories(values):
    out = []
    seen = set()
    for raw in values or []:
        slug = str(raw).strip()
        if not slug:
            continue
        if not _CATEGORY_RE.match(slug):
            raise CliError(f"invalid category slug: {slug!r}", code="invalid_metadata",
                           exit_code=EXIT_FAILURE,
                           hint="use lowercase letters, digits and dashes (max 24 chars)")
        if slug in seen:
            continue
        seen.add(slug)
        out.append(slug)
    if len(out) > 8:
        raise CliError("at most 8 categories are allowed", code="invalid_metadata",
                       exit_code=EXIT_FAILURE)
    return out


def cmd_publish(args, env):
    store_arg = str(args.store)
    is_url = store_arg.startswith("http://") or store_arg.startswith("https://")
    channels = []
    for ch in (args.channel or []):
        if ch not in channels:
            channels.append(ch)
    if is_url:
        if args.no_publish and channels:
            raise CliError("--channel cannot be combined with --no-publish",
                           code="usage", exit_code=EXIT_USAGE)
        explicit_token = bool(args.token or env.get("PLAYOS_MARKETPLACE_TOKEN"))
        token = args.token or env.get("PLAYOS_MARKETPLACE_TOKEN")
        if not token:
            token = auth.access_token(env)
        notes = None
        if args.release_notes_file:
            notes = _read_release_notes(args.release_notes_file, env)
        categories = _validate_categories(args.category)
        kwargs = dict(publish=not args.no_publish, env=env,
                      delta_from=args.delta_from,
                      delta_key=args.delta_key if args.delta_key else args.key,
                      no_delta=args.no_delta,
                      channels=channels or ["prod"],
                      release_notes=notes, categories=categories or None)
        try:
            payload = store.publish_hosted(store_arg, args.file, token, **kwargs)
        except CliError as exc:
            if exc.code == "unauthorized" and not explicit_token:
                # Cached access token was rejected: refresh once and retry.
                token = auth.access_token(env, force_refresh=True)
                payload = store.publish_hosted(store_arg, args.file, token, **kwargs)
            else:
                raise
        if args.as_json:
            _json_out(payload)
        else:
            print(f"published {payload['app_id']} {payload['version']} to "
                  f"{payload['store']} ({payload['status']})")
            if payload.get("channels"):
                print("channels: " + ", ".join(payload["channels"]))
            print(f"catalog_url: {payload['catalog_url']}")
        return EXIT_OK
    if "://" in store_arg:
        raise CliError(
            f"unsupported store URL: {store_arg!r}", code="unsupported_store_url",
            exit_code=EXIT_USAGE,
            hint="use an http(s) marketplace URL or a local static store directory")
    if args.channel or args.release_notes_file or args.category:
        raise CliError("--channel/--release-notes-file/--category are only valid for http(s) hosted stores",
                       code="usage", exit_code=EXIT_USAGE)
    if args.token:
        raise CliError("--token is only valid with an http(s) --store URL",
                       code="usage", exit_code=EXIT_USAGE,
                       hint="omit --token for a v1 static store directory")
    payload = store.publish_package(args.store, args.file, base_url=args.base_url,
                                    package_key=args.key, env=env,
                                    delta_from=args.delta_from,
                                    delta_key=args.delta_key,
                                    no_delta=args.no_delta)
    if args.as_json:
        _json_out(payload)
    else:
        print(f"published {payload['filename']} to {payload['store_dir']}")
        print(f"catalog generated_at: {payload['generated_at']}")
        print(f"public_key: {payload['public_key_b64']}")
    return EXIT_OK

def main(argv=None):
    global _JSON_MODE
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" in argv:
        idx = argv.index("--")
        left, extra = argv[:idx], argv[idx + 1:]
    else:
        left, extra = argv, []
    _JSON_MODE = "--json" in left
    parser = build_parser()
    args = parser.parse_args(left)
    args.extra = extra
    if args.command is None:
        parser.print_help()
        return EXIT_OK
    env = os.environ
    try:
        if args.command == "templates":
            return cmd_templates_list(args, env)
        if args.command == "sdk":
            return cmd_sdk(args, env)
        if args.command == "doctor":
            return cmd_doctor(args, env)
        if args.command == "lock":
            return cmd_lock(args, env)
        if args.command == "new":
            return cmd_new(args, env)
        if args.command == "validate":
            return cmd_validate(args, env)
        if args.command == "check":
            return cmd_check(args, env)
        if args.command == "asset":
            if getattr(args, "asset_action", None) == "generate":
                return cmd_asset_generate(args, env)
            return cmd_asset_check(args, env)
        if args.command == "context":
            return cmd_context(args, env)
        if args.command == "explain":
            return cmd_explain(args, env)
        if args.command == "mcp":
            return cmd_mcp(args, env)
        if args.command == "ci":
            return cmd_ci(args, env)
        if args.command == "build":
            return cmd_build(args, env)
        if args.command == "run":
            return cmd_run(args, env)
        if args.command == "session":
            return cmd_session(args, env)
        if args.command == "deploy":
            return cmd_deploy(args, env)
        if args.command == "logs":
            return cmd_logs(args, env)
        if args.command == "dev":
            return cmd_dev(args, env)
        if args.command == "profile":
            return cmd_profile(args, env)
        if args.command == "bench":
            return cmd_bench(args, env)
        if args.command == "crash":
            return cmd_crash(args, env)
        if args.command == "test":
            return cmd_test(args, env)
        if args.command == "pkg":
            return cmd_pkg(args, env)
        if args.command == "store":
            return cmd_store(args, env)
        if args.command == "auth":
            return cmd_auth(args, env)
        if args.command == "publish":
            return cmd_publish(args, env)
        raise CliError(f"unknown command: {args.command}", code="usage",
                       exit_code=EXIT_USAGE)
    except CliError as exc:
        payload = {"ok": False, "error": exc.to_dict()}
        if "errors" in exc.extra:
            payload["errors"] = exc.extra["errors"]
        if _JSON_MODE:
            _json_out(payload)
        else:
            print(f"error: {exc.message}", file=sys.stderr)
            if exc.hint:
                print(f"hint: {exc.hint}", file=sys.stderr)
            for e in exc.extra.get("errors", []):
                field = f" [{e.get('field')}]" if e.get("field") else ""
                print(f"  {e.get('message')}{field}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
