const std = @import("std");

pub fn build(b: *std.Build) void {
    const target = b.standardTargetOptions(.{});
    const optimize = b.standardOptimizeOption(.{});
    const exe = b.addExecutable(.{
        .name = "game",
        .root_source_file = b.path("src/main.zig"),
        .target = target,
        .optimize = optimize,
    });
    exe.linkLibC();
    if (std.process.getEnvVarOwned(b.allocator, "PLAYOS_SDK")) |sdk| {
        const desktop = if (std.process.getEnvVarOwned(b.allocator, "PLAYOS_PROFILE")) |p|
            std.mem.eql(u8, p, "desktop")
        else |_| false;
        const api_inc = if (desktop) "desktop/install/include" else "include";
        const sdl_inc = if (desktop) "frameworks/sdl3/desktop/include" else "frameworks/sdl3/include";
        const api_lib = if (desktop) "desktop/install/lib" else "lib";
        const sdl_lib = if (desktop) "frameworks/sdl3/desktop/lib" else "frameworks/sdl3/lib";
        exe.addIncludePath(.{ .cwd_relative = std.fs.path.join(b.allocator, &.{ sdk, api_inc }) catch unreachable });
        exe.addIncludePath(.{ .cwd_relative = std.fs.path.join(b.allocator, &.{ sdk, sdl_inc }) catch unreachable });
        exe.addLibraryPath(.{ .cwd_relative = std.fs.path.join(b.allocator, &.{ sdk, api_lib }) catch unreachable });
        exe.addLibraryPath(.{ .cwd_relative = std.fs.path.join(b.allocator, &.{ sdk, sdl_lib }) catch unreachable });
        exe.linkSystemLibrary("playos");
        exe.linkSystemLibrary("SDL3");
    } else |_| {}
    b.installArtifact(exe);
}
