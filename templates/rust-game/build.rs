use std::env;
use std::path::Path;

fn main() {
    println!("cargo:rerun-if-env-changed=PLAYOS_SDK");
    println!("cargo:rerun-if-env-changed=PLAYOS_PROFILE");
    let Ok(sdk) = env::var("PLAYOS_SDK") else {
        println!("cargo:warning=PLAYOS_SDK is not set; link paths are not configured");
        return;
    };
    let desktop = env::var("PLAYOS_PROFILE").map(|v| v == "desktop").unwrap_or(false);
    let (playos_lib, sdl_lib) = if desktop {
        (format!("{sdk}/desktop/install/lib"), format!("{sdk}/frameworks/sdl3/desktop/lib"))
    } else {
        (format!("{sdk}/lib"), format!("{sdk}/frameworks/sdl3/lib"))
    };
    for path in [playos_lib, sdl_lib] {
        if Path::new(&path).is_dir() {
            println!("cargo:rustc-link-search=native={path}");
        }
    }
    println!("cargo:rustc-link-lib=playos");
    println!("cargo:rustc-link-lib=SDL3");
}
