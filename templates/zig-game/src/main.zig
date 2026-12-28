//! zig-game — PlayOS Zig FFI starter (Sprint 129).
//! Uses @cImport against libplayos + SDL3 headers; Zig toolchain is external.

const std = @import("std");

const c = @cImport({
    @cInclude("playos/playos.h");
    @cInclude("SDL3/SDL.h");
});

pub fn main() !void {
    const api = c.playos_system_api_version();
    const sdl = c.SDL_GetVersion();
    std.debug.print("zig-game: libplayos API {d} SDL {d}\n", .{ api, sdl });

    var event: c.PlayOSLifecycleEvent = c.PLAYOS_LIFECYCLE_FOREGROUND;
    while (c.playos_lifecycle_poll(&event) == 1) {
        std.debug.print("zig-game: lifecycle event {d}\n", .{@intFromEnum(event)});
        if (event == c.PLAYOS_LIFECYCLE_TERMINATE) break;
    }
}
