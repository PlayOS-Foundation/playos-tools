# SPDX-License-Identifier: MIT
"""Canonical template registry, resolution, project scaffolding."""

import json
import re
import shutil
from pathlib import Path

from . import recipe as recipe_mod
from .errors import CliError
from .manifest import is_safe_id, validate_manifest

# Metadata lives here (not inside template dirs) so templates stay copyable as-is.
REGISTRY = [
    {
        "id": "gl-wsi",
        "title": "GL WSI",
        "description": "Raw Wayland + EGL/OpenGL starter (GLES3 default or desktop GL 4.6 core)",
        "build_system": "cmake",
        "variants": ["gles3", "gl46"],
        "default_variant": "gles3",
        "variant_var": "PLAYOS_GL_API",
        "profiles": ["device", "desktop", "emulator"],
    },
    {
        "id": "raylib-game",
        "title": "Raylib Game",
        "description": "Raylib 6.0 starter (ES3 default or desktop GL 4.3 core)",
        "build_system": "cmake",
        "variants": ["es3", "gl43"],
        "default_variant": "es3",
        "variant_var": "PLAYOS_RAYLIB_VARIANT",
        "profiles": ["device", "desktop", "emulator"],
    },
    {
        "id": "raylib-2d-starter",
        "title": "Raylib 2D Starter",
        "description": "Richer Raylib 6.0 2D starter: lifecycle, input, saves/cache, audio, assets, fractional layout, optional perf",
        "build_system": "cmake",
        "variants": ["es3", "gl43"],
        "default_variant": "es3",
        "variant_var": "PLAYOS_RAYLIB_VARIANT",
        "profiles": ["device", "desktop", "emulator"],
    },
    {
        "id": "cpp-game",
        "title": "C++ Raylib Game",
        "description": "C++17 + Raylib 6.0 starter (ES3 default or GL43), libplayos C ABI",
        "build_system": "cmake",
        "variants": ["es3", "gl43"],
        "default_variant": "es3",
        "variant_var": "PLAYOS_RAYLIB_VARIANT",
        "profiles": ["device", "desktop", "emulator"],
    },
    {
        "id": "sdl3-game",
        "title": "SDL3 Game",
        "description": "SDL3 3.4.20 + playos_sdl bridge + Meson starter (gl33; device/emulator/desktop)",
        "build_system": "meson",
        "variants": [],
        "default_variant": None,
        "variant_var": None,
        "profiles": ["device", "desktop", "emulator"],
    },
    {
        "id": "vulkan-wsi",
        "title": "Vulkan WSI",
        "description": "Raw Wayland + Vulkan 1.3 starter with host-compiled SPIR-V",
        "build_system": "cmake",
        "variants": [],
        "default_variant": None,
        "variant_var": None,
        "profiles": ["device", "desktop", "emulator"],
    },
    {
        "id": "rust-game",
        "title": "Rust FFI Game",
        "description": "Rust skeleton using libplayos + SDL3 C ABI (external Cargo toolchain)",
        "build_system": "cargo",
        "variants": [],
        "default_variant": None,
        "variant_var": None,
        "profiles": ["device", "desktop"],
    },
    {
        "id": "zig-game",
        "title": "Zig FFI Game",
        "description": "Zig skeleton using @cImport libplayos + SDL3 headers (external Zig toolchain)",
        "build_system": "zig",
        "variants": [],
        "default_variant": None,
        "variant_var": None,
        "profiles": ["device", "desktop"],
    },
    {
        "id": "raylib-recipe",
        "title": "Raylib Recipe",
        "description": "Data-driven Raylib 6.0 recipe runtime (game-recipe-v1) with bundled procedural packs",
        "build_system": "cmake",
        "variants": ["es3", "gl43"],
        "default_variant": "es3",
        "variant_var": "PLAYOS_RAYLIB_VARIANT",
        "profiles": ["device", "desktop", "emulator"],
    },
]

_BUILD_FILE = {"cmake": "CMakeLists.txt", "meson": "meson.build",
               "cargo": "Cargo.toml", "zig": "build.zig"}

_IGNORE = shutil.ignore_patterns(
    ".git", ".gitignore", "__pycache__", "*.pyc", "build-device", "build-desktop",
    "build-emulator", "build-*", ".playos-cross.ini", "target", "zig-out",
    ".zig-cache", "zig-cache",
)


def template_ids():
    return [t["id"] for t in REGISTRY]


def _required_files(meta):
    if meta["id"] == "cpp-game":
        return ["manifest.json", "README.md", "src/main.cpp", "assets/icon.png",
                "CMakeLists.txt"]
    if meta["id"] == "rust-game":
        return ["manifest.json", "README.md", "src/main.rs", "assets/icon.png",
                "Cargo.toml", "build.rs"]
    if meta["id"] == "zig-game":
        return ["manifest.json", "README.md", "src/main.zig", "assets/icon.png",
                "build.zig"]
    if meta["id"] == "raylib-recipe":
        return ["manifest.json", "README.md", "src/main.c", "src/recipe.c",
                "src/recipe.h", "assets/icon.png", "assets/player.png",
                "assets/enemy.png", "assets/collectible.png", "assets/hazard.png",
                "assets/brick.png", "assets/ball.png", "assets/sfx.wav",
                "data/recipe.json", "CMakeLists.txt"]
    files = ["manifest.json", "README.md", "src/main.c", "assets/icon.png",
             _BUILD_FILE[meta["build_system"]]]
    if meta["id"] == "gl-wsi":
        files += ["resources/quad_gles3.vs", "resources/quad_gles3.fs",
                  "resources/quad_gl46.vs", "resources/quad_gl46.fs"]
    elif meta["id"] == "vulkan-wsi":
        files += ["shaders/tri.vert", "shaders/tri.frag"]
    elif meta["id"] == "raylib-2d-starter":
        files += ["assets/beep.wav", "assets/locales/en.json"]
    return files


def resolve_templates_dir(sdk_root, env=None):
    from .sdk_info import resolve_templates_dir as _resolve
    return _resolve(sdk_root, env)


def _recipe_entries(tdir):
    rdir = Path(tdir) / "recipes"
    if not rdir.is_dir():
        return []
    out = []
    try:
        files = sorted(rdir.glob("*.json"), key=lambda p: p.name.encode("utf-8"))
    except OSError:
        return []
    for path in files:
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CliError(f"invalid recipe pack {path.name}: {exc}",
                           code="recipe_invalid", exit_code=1)
        rid = obj.get("id") if isinstance(obj, dict) else None
        out.append({
            "id": rid if isinstance(rid, str) and rid else path.stem,
            "title": obj.get("title") if isinstance(obj, dict) and isinstance(obj.get("title"), str) else path.stem,
            "genre": obj.get("genre") if isinstance(obj, dict) and isinstance(obj.get("genre"), str) else "",
        })
    out.sort(key=lambda e: e["id"])
    return out


def list_templates(templates_dir):
    templates_dir = Path(templates_dir)
    if not templates_dir.is_dir():
        raise CliError(
            f"templates directory not found: {templates_dir}",
            code="templates_missing", exit_code=1,
            hint="run playos-refdistro/scripts/export-sdk.sh or set PLAYOS_TEMPLATES_DIR",
        )
    out = []
    for meta in REGISTRY:
        tdir = templates_dir / meta["id"]
        if not tdir.is_dir():
            raise CliError(
                f"canonical template missing: {tdir}",
                code="template_missing", exit_code=1,
                hint="re-check the SDK/templates checkout",
            )
        entry = dict(meta)
        entry["template_dir"] = str(tdir)
        entry["required_files"] = _required_files(meta)
        entry["recipes"] = _recipe_entries(tdir)
        try:
            manifest = json.loads((tdir / "manifest.json").read_text(encoding="utf-8"))
            entry["manifest_id"] = manifest.get("id")
            entry["graphics"] = manifest.get("graphics")
        except (OSError, ValueError):
            entry["manifest_id"] = None
            entry["graphics"] = None
        out.append(entry)
    return out


def get_template(name, templates_dir):
    if name not in template_ids():
        raise CliError(
            f"unknown template: {name}",
            code="unknown_template", exit_code=2,
            hint="available templates: " + ", ".join(template_ids()),
        )
    for entry in list_templates(templates_dir):
        if entry["id"] == name:
            return entry
    raise CliError(f"unknown template: {name}", code="unknown_template", exit_code=2)


def new_project(template_name, dest, *, project_id=None, name=None, version=None,
                description=None, force=False, recipe=None, templates_dir=None,
                max_api_version=1):
    dest = Path(dest).expanduser()
    if not templates_dir:
        raise CliError("templates directory not resolved", code="templates_missing",
                       exit_code=1)
    meta = get_template(template_name, templates_dir)
    src = Path(meta["template_dir"])
    available = [r["id"] for r in (meta.get("recipes") or [])]
    chosen_recipe = None
    if available:
        if recipe is None:
            chosen_recipe = "arcade-dodge" if "arcade-dodge" in available else available[0]
        elif recipe in available:
            chosen_recipe = recipe
        else:
            raise CliError(
                f"unknown recipe pack {recipe!r} for template {template_name}",
                code="unknown_recipe", exit_code=2,
                hint="available recipes: " + ", ".join(available))
    elif recipe is not None:
        raise CliError(
            f"template {template_name} has no bundled recipes",
            code="unknown_recipe", exit_code=2,
            hint="use a recipe template such as raylib-recipe")

    if dest.exists():
        if not dest.is_dir():
            raise CliError(f"target exists and is not a directory: {dest}",
                           code="target_not_directory", exit_code=1)
        if any(dest.iterdir()) and not force:
            raise CliError(
                f"target directory is not empty: {dest}",
                code="target_not_empty", exit_code=1,
                hint="pass --force to copy into an existing directory",
            )
        shutil.copytree(src, dest, dirs_exist_ok=True, ignore=_IGNORE)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest, ignore=_IGNORE)

    new_id = project_id if project_id else dest.name
    if not is_safe_id(new_id):
        raise CliError(
            f"invalid project id: {new_id!r}",
            code="invalid_id", exit_code=2,
            hint="use letters/digits/._- (no path separators, '..' or whitespace); pass --id",
        )

    manifest_path = dest / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CliError(f"cannot read template manifest: {exc}",
                       code="manifest_unreadable", exit_code=1)

    old_id = manifest.get("id", "")
    old_name = manifest.get("name", "")
    new_name = name if name else dest.name
    new_version = version if version else manifest.get("version", "1.0.0")
    if description is not None:
        manifest["description"] = description
    manifest["id"] = new_id
    manifest["name"] = new_name
    manifest["version"] = new_version
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")

    readme_path = dest / "README.md"
    if readme_path.is_file():
        text = readme_path.read_text(encoding="utf-8")
        if old_id and old_id != new_id:
            text = text.replace(old_id, new_id)
        if old_name and old_name != new_name:
            text = text.replace(old_name, new_name)
        readme_path.write_text(text, encoding="utf-8")

    if chosen_recipe is not None:
        pack_src = src / "recipes" / f"{chosen_recipe}.json"
        try:
            pack_obj = json.loads(pack_src.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CliError(f"cannot read bundled recipe pack: {exc}",
                           code="recipe_invalid", exit_code=1)
        recipe_dir = dest / "data"
        recipe_dir.mkdir(parents=True, exist_ok=True)
        (recipe_dir / "recipe.json").write_text(
            json.dumps(pack_obj, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
        recipe_errors = recipe_mod.validate_recipe(pack_obj, root=dest)
        if recipe_errors:
            raise CliError("installed recipe failed validation",
                           code="recipe_invalid", exit_code=1,
                           extra={"errors": recipe_errors})
        recipes_copy = dest / "recipes"
        if recipes_copy.is_dir():
            shutil.rmtree(recipes_copy)

    errors = validate_manifest(manifest, root=dest, max_api_version=max_api_version)
    if errors:
        raise CliError(
            "scaffolded project failed manifest validation",
            code="manifest_invalid", exit_code=1,
            extra={"errors": errors},
        )

    next_commands = [f'"$PLAYOS_SDK/bin/playos" validate "{dest}"']
    if meta["build_system"] in ("cmake", "meson"):
        next_commands.insert(0, f'"$PLAYOS_SDK/bin/playos" build "{dest}" --profile device')
    else:
        next_commands.append(
            f"see {dest}/README.md for {meta['build_system']} toolchain build/check commands")
    return {
        "ok": True,
        "template": template_name,
        "project_dir": str(dest.resolve()),
        "manifest_id": new_id,
        "name": new_name,
        "version": new_version,
        "build_system": meta["build_system"],
        "variants": meta["variants"],
        "profiles": meta["profiles"],
        "recipe": chosen_recipe,
        "recipe_path": (str(dest / "data" / "recipe.json")
                        if chosen_recipe is not None else None),
        "next_commands": next_commands,
    }
