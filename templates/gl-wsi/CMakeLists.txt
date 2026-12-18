cmake_minimum_required(VERSION 3.18)
project(playos-template-gl-wsi C)

set(CMAKE_C_STANDARD 99)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)

set(PLAYOS_GL_API "gles3" CACHE STRING "GL API: gles3 or gl46")
set_property(CACHE PLAYOS_GL_API PROPERTY STRINGS gles3 gl46)
if(NOT PLAYOS_GL_API MATCHES "^(gles3|gl46)$")
    message(FATAL_ERROR "PLAYOS_GL_API must be 'gles3' or 'gl46' (got '${PLAYOS_GL_API}')")
endif()

if(NOT DEFINED ENV{PLAYOS_SDK})
    message(FATAL_ERROR "PLAYOS_SDK must point at the PlayOS SDK root (sdk/)")
endif()
set(PLAYOS_SDK "$ENV{PLAYOS_SDK}")

find_package(PkgConfig REQUIRED)

set(PLAYOS_PLATFORM_API_DIR "" CACHE PATH "Path to the SDK/platform-api root providing playos/playos.h and libplayos")
if(NOT PLAYOS_PLATFORM_API_DIR)
    set(PLAYOS_PLATFORM_API_DIR "${PLAYOS_SDK}")
endif()

find_path(PLAYOS_INCLUDE_DIR playos/playos.h
    HINTS "${PLAYOS_PLATFORM_API_DIR}/include"
          "${PLAYOS_PLATFORM_API_DIR}/install/include"
    REQUIRED)
find_library(PLAYOS_LIB playos
    HINTS "${PLAYOS_PLATFORM_API_DIR}/lib"
          "${PLAYOS_PLATFORM_API_DIR}/build"
          "${PLAYOS_PLATFORM_API_DIR}/install/lib"
    REQUIRED)

pkg_check_modules(EGL REQUIRED IMPORTED_TARGET egl)
pkg_check_modules(WAYLAND_EGL REQUIRED IMPORTED_TARGET wayland-egl)
if(PLAYOS_GL_API STREQUAL "gl46")
    pkg_check_modules(GL REQUIRED IMPORTED_TARGET gl)
    set(GL_LINK_TARGET PkgConfig::GL)
    set(GL_DEFS PLAYOS_GL_API_GL46=1)
else()
    pkg_check_modules(GLESV2 REQUIRED IMPORTED_TARGET glesv2)
    set(GL_LINK_TARGET PkgConfig::GLESV2)
    set(GL_DEFS "")
endif()

pkg_check_modules(WAYLAND_CLIENT REQUIRED IMPORTED_TARGET wayland-client)

set(WAYLAND_PROTOCOLS_DIR "" CACHE PATH "wayland-protocols data dir (stable/xdg-shell/xdg-shell.xml)")
if(NOT WAYLAND_PROTOCOLS_DIR)
    pkg_get_variable(WAYLAND_PROTOCOLS_DIR wayland-protocols pkgdatadir)
endif()
if(NOT WAYLAND_PROTOCOLS_DIR)
    message(FATAL_ERROR "wayland-protocols pkgdatadir not found; set WAYLAND_PROTOCOLS_DIR")
endif()
set(XDG_SHELL_XML "${WAYLAND_PROTOCOLS_DIR}/stable/xdg-shell/xdg-shell.xml")
if(NOT EXISTS "${XDG_SHELL_XML}")
    message(FATAL_ERROR "xdg-shell.xml not found at ${XDG_SHELL_XML}")
endif()
find_program(WAYLAND_SCANNER wayland-scanner REQUIRED)

set(GEN_DIR "${CMAKE_CURRENT_BINARY_DIR}/gen")
file(MAKE_DIRECTORY "${GEN_DIR}")
add_custom_command(
    OUTPUT "${GEN_DIR}/xdg-shell-client-protocol.h" "${GEN_DIR}/xdg-shell-protocol.c"
    COMMAND "${WAYLAND_SCANNER}" client-header "${XDG_SHELL_XML}" "${GEN_DIR}/xdg-shell-client-protocol.h"
    COMMAND "${WAYLAND_SCANNER}" private-code "${XDG_SHELL_XML}" "${GEN_DIR}/xdg-shell-protocol.c"
    DEPENDS "${XDG_SHELL_XML}"
    COMMENT "Generating xdg-shell client protocol")

add_executable(game src/main.c "${GEN_DIR}/xdg-shell-protocol.c")
target_include_directories(game PRIVATE ${PLAYOS_INCLUDE_DIR} "${GEN_DIR}")
target_compile_definitions(game PRIVATE ${GL_DEFS})
target_compile_options(game PRIVATE -Wall -Wextra)
target_link_libraries(game PRIVATE
    ${PLAYOS_LIB}
    PkgConfig::EGL
    PkgConfig::WAYLAND_CLIENT
    PkgConfig::WAYLAND_EGL
    ${GL_LINK_TARGET}
    m)
set_target_properties(game PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
