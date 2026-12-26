"""`playos` CLI argument parsing, JSON/output contract and exit codes."""

import argparse
import json
import os
import sys

from . import __version__, build, doctor, manifest, run, sdk_info, templates
from .errors import CliError

_JSON_MODE = False
EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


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


def build_parser():
    parser = PlayOSArgumentParser(
        prog="playos",
        description="PlayOS SDK project lifecycle CLI (templates, new, validate, build, "
                    "run, test, doctor, sdk info).",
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
    p_new.add_argument("template", help="template id (gl-wsi, raylib-game, sdl3-game, vulkan-wsi)")
    p_new.add_argument("dir", help="target project directory")
    p_new.add_argument("--id", dest="project_id", help="manifest id (default: directory name)")
    p_new.add_argument("--name", help="manifest display name (default: directory name)")
    p_new.add_argument("--version", dest="version", help="manifest version (default: template)")
    p_new.add_argument("--description", help="manifest description (default: template)")
    p_new.add_argument("--force", action="store_true", help="copy into a non-empty directory")
    _add_json(p_new)

    # validate
    p_val = sub.add_parser("validate", help="validate a project manifest")
    p_val.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_val.add_argument("--installed", action="store_true",
                       help="also check id==directory and the payload executable")
    _add_json(p_val)

    # build
    p_build = sub.add_parser("build", help="build for device, desktop or emulator (build-only)")
    p_build.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_build.add_argument("--profile", required=True, help="device, desktop or emulator")
    p_build.add_argument("--variant", help="gles3, gl46 (gl-wsi) or es3, gl43 (raylib-game)")
    p_build.add_argument("--build-dir", help="build directory (default: <project>/build-<profile>)")
    _add_json(p_build)

    # run
    p_run = sub.add_parser("run", help="run a built project on desktop or emulator")
    p_run.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_run.add_argument("--profile", required=True, help="desktop or emulator (device is S94)")
    p_run.add_argument("--variant", help="build variant when building")
    p_run.add_argument("--build-dir", help="build directory")
    grp = p_run.add_mutually_exclusive_group()
    grp.add_argument("--build", action="store_true", help="build before running (default)")
    grp.add_argument("--no-build", action="store_true", help="use the existing build")
    p_run.add_argument("--timeout", help="emulator run timeout seconds")
    p_run.add_argument("--display", help="emulator display: none or sdl")
    p_run.add_argument("--gamepad", help="emulator host evdev device")
    p_run.add_argument("--keep", action="store_true", help="emulator: keep disks/logs")
    _add_json(p_run)

    # test
    p_test = sub.add_parser("test", help="validate and build the supported profiles")
    p_test.add_argument("dir", nargs="?", default=".", help="project directory (default: cwd)")
    p_test.add_argument("--variant", help="build variant")
    _add_json(p_test)

    # doctor
    p_doc = sub.add_parser("doctor", help="check SDK and host prerequisites")
    _add_json(p_doc)

    # sdk info
    p_sdk = sub.add_parser("sdk", help="SDK information")
    ssub = p_sdk.add_subparsers(dest="sdk_action", required=True,
                                parser_class=PlayOSArgumentParser)
    p_info = ssub.add_parser("info", help="show SDK root/version/template information")
    _add_json(p_info)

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
                    "templates_dir", "templates"):
            print(f"{key}: {payload.get(key)}")
    return EXIT_OK


def cmd_doctor(args, env):
    payload = doctor.run(env=env)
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
    payload = templates.new_project(
        args.template, args.dir, project_id=args.project_id, name=args.name,
        version=args.version, description=args.description, force=args.force,
        templates_dir=tdir, max_api_version=_max_api(root),
    )
    if args.as_json:
        _json_out(payload)
    else:
        print(f"created {payload['template']} project at {payload['project_dir']} "
              f"(id {payload['manifest_id']})")
        print("next:")
        for cmd in payload["next_commands"]:
            print(f"  {cmd}")
    return EXIT_OK


def cmd_validate(args, env):
    root, _ = _sdk_root(env)
    payload = manifest.validate_project(args.dir, installed=args.installed,
                                        max_api_version=_max_api(root))
    if args.as_json:
        _json_out(payload)
    elif payload["ok"]:
        print(f"manifest ok: {payload['manifest_path']}")
    else:
        for e in payload["errors"]:
            field = f" [{e['field']}]" if e.get("field") else ""
            print(f"manifest invalid{field}: {e['message']}", file=sys.stderr)
    return EXIT_OK if payload["ok"] else EXIT_FAILURE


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
    if profile == "device":
        raise CliError(
            "run --profile device is not implemented until Sprint 94",
            code="not_implemented", exit_code=EXIT_USAGE,
            hint="use playos-dev/rogallydeveloper for device deployment; "
                 "device deploy/run lands in Sprint 94 (use --profile emulator or "
                 "desktop for now)",
        )
    if profile not in ("desktop", "emulator"):
        raise CliError(f"unknown run profile: {profile}", code="invalid_profile",
                       exit_code=EXIT_USAGE, hint="profiles: desktop, emulator")
    build_first = not args.no_build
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


def cmd_test(args, env):
    root, _ = _sdk_root(env)
    project = os.path.abspath(args.dir)
    val = manifest.validate_project(project, max_api_version=_max_api(root))
    if not val["ok"]:
        payload = {"ok": False, "project": val["root"], "manifest": val["manifest"],
                   "profiles_tested": [], "results": [], "errors": val["errors"]}
        if args.as_json:
            _json_out(payload)
        else:
            for e in val["errors"]:
                print(f"manifest invalid: {e['message']}", file=sys.stderr)
        return EXIT_FAILURE
    try:
        build_system = build.detect_build_system(project)
    except CliError as exc:
        payload = {"ok": False, "project": val["root"], "manifest": val["manifest"],
                   "profiles_tested": [], "results": [],
                   "error": exc.to_dict()}
        if args.as_json:
            _json_out(payload)
        else:
            print(f"error: {exc.message}", file=sys.stderr)
        return EXIT_FAILURE

    profiles = ["device"] + (["desktop"] if build_system == "cmake" else [])
    results = []
    ok_all = True
    for profile in profiles:
        try:
            res = build.run_build(project, profile, variant=args.variant,
                                  extra_args=args.extra, env=env)
            results.append({"profile": profile, "ok": True,
                            "artifact": res["artifact"], "abi": res["abi"],
                            "build_dir": res["build_dir"]})
        except CliError as exc:
            ok_all = False
            results.append({"profile": profile, "ok": False,
                            "error": exc.to_dict()})
    payload = {"ok": ok_all, "project": val["root"], "manifest": val["manifest"],
               "profiles_tested": profiles, "results": results}
    if args.as_json:
        _json_out(payload)
    else:
        print(f"manifest ok: {val['manifest_path']}")
        for r in results:
            if r["ok"]:
                print(f"build {r['profile']}: ok ({r['artifact']}, abi={r['abi']})")
            else:
                print(f"build {r['profile']}: FAIL ({r['error']['message']})",
                      file=sys.stderr)
    return EXIT_OK if ok_all else EXIT_FAILURE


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
            return cmd_sdk_info(args, env)
        if args.command == "doctor":
            return cmd_doctor(args, env)
        if args.command == "new":
            return cmd_new(args, env)
        if args.command == "validate":
            return cmd_validate(args, env)
        if args.command == "build":
            return cmd_build(args, env)
        if args.command == "run":
            return cmd_run(args, env)
        if args.command == "test":
            return cmd_test(args, env)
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
