cmake_minimum_required(VERSION 3.18)
project(playos-template-raylib-recipe C)

set(CMAKE_C_STANDARD 99)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)

set(PLAYOS_PROFILE "device" CACHE STRING "PlayOS SDK profile: device or desktop")
set(PLAYOS_RAYLIB_VARIANT "es3" CACHE STRING "Raylib variant: es3 or gl43")
set_property(CACHE PLAYOS_RAYLIB_VARIANT PROPERTY STRINGS es3 gl43)
if(NOT PLAYOS_RAYLIB_VARIANT MATCHES "^(es3|gl43)$")
    message(FATAL_ERROR "PLAYOS_RAYLIB_VARIANT must be 'es3' or 'gl43' (got '${PLAYOS_RAYLIB_VARIANT}')")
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

set(RAYLIB_DIR "" CACHE PATH "Host raylib build/install tree (desktop profile)")
set(RAYLIB_LINK "")

if(PLAYOS_PROFILE STREQUAL "desktop")
    if(NOT RAYLIB_DIR)
        set(RAYLIB_DIR "${PLAYOS_SDK}/frameworks/raylib/desktop")
    endif()
    find_path(RAYLIB_INCLUDE_DIR raylib.h HINTS "${RAYLIB_DIR}/include" REQUIRED)
    find_library(RAYLIB_LIB raylib HINTS "${RAYLIB_DIR}/lib" REQUIRED)
    set(RAYLIB_LINK "${RAYLIB_LIB}")
else()
    if(PLAYOS_RAYLIB_VARIANT STREQUAL "gl43")
        pkg_check_modules(RAYLIB_PC REQUIRED IMPORTED_TARGET raylib-playos-gl43)
    else()
        pkg_check_modules(RAYLIB_PC REQUIRED IMPORTED_TARGET raylib-playos)
    endif()
    set(RAYLIB_LINK PkgConfig::RAYLIB_PC)
endif()

add_executable(game src/main.c src/recipe.c)
target_include_directories(game PRIVATE ${PLAYOS_INCLUDE_DIR})
if(RAYLIB_INCLUDE_DIR)
    target_include_directories(game PRIVATE ${RAYLIB_INCLUDE_DIR})
endif()
target_compile_options(game PRIVATE -Wall -Wextra)
target_link_libraries(game PRIVATE ${PLAYOS_LIB} ${RAYLIB_LINK} m)

# Optional header-only frame telemetry when the exported SDK provides it.
if(EXISTS "${PLAYOS_SDK}/include/playos_perf.h")
    target_include_directories(game PRIVATE "${PLAYOS_SDK}/include")
    target_compile_definitions(game PRIVATE PLAYOS_HAVE_PERF=1 _POSIX_C_SOURCE=199309L)
endif()

set_target_properties(game PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
