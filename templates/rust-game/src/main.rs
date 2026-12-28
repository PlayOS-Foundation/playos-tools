//! rust-game — PlayOS Rust FFI starter (Sprint 129).
//!
//! Calls the public libplayos C ABI plus SDL3 version lookup through hand-written
//! FFI declarations. The SDK supplies headers/libraries; Rust/Cargo are external
//! prerequisites (no bundled Rust runtime). See README.md for device/desktop
//! cross-build setup.

use std::os::raw::c_char;

#[link(name = "playos")]
extern "C" {
    fn playos_system_api_version() -> u32;
    fn playos_system_gpu_description() -> *const c_char;
    fn playos_lifecycle_poll(event: *mut i32) -> i32;
}

#[link(name = "SDL3")]
extern "C" {
    fn SDL_GetVersion() -> i32;
}

fn main() {
    unsafe {
        let api = playos_system_api_version();
        let sdl = SDL_GetVersion();
        let gpu = playos_system_gpu_description();
        let gpu_text = if gpu.is_null() {
            "unknown".to_string()
        } else {
            std::ffi::CStr::from_ptr(gpu).to_string_lossy().into_owned()
        };
        println!("rust-game: libplayos API {} SDL {} GPU {}", api, sdl, gpu_text);

        let mut event: i32 = 0;
        while playos_lifecycle_poll(&mut event) == 1 {
            println!("rust-game: lifecycle event {}", event);
            if event == 4 {
                break;
            }
        }
    }
}
