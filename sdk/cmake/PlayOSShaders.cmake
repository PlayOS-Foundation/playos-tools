# PlayOSShaders.cmake — compile GLSL shaders to Vulkan 1.3 SPIR-V on the host.
#
# Host-only build helper; never shipped or run on the device. Requires
# glslangValidator (Debian/Ubuntu: glslang-tools, installed by
# playos-refdistro/scripts/setup-ubuntu.sh) or glslc via PLAYOS_SPIRV_COMPILER.
#
# Usage:
#   list(APPEND CMAKE_MODULE_PATH "$ENV{PLAYOS_SDK}/cmake")
#   include(PlayOSShaders)
#   playos_compile_spirv(
#       SOURCES shaders/tri.vert shaders/tri.frag
#       OUTPUT_DIR "${CMAKE_CURRENT_BINARY_DIR}/resources"
#       OUTPUTS_VAR SPV_FILES)
#   add_custom_target(shaders ALL DEPENDS ${SPV_FILES})
#   add_dependencies(game shaders)
#
# Output naming: <OUTPUT_DIR>/<source basename>.spv (tri.vert -> tri.vert.spv).

include_guard(GLOBAL)

set(PLAYOS_SPIRV_COMPILER "" CACHE FILEPATH
    "Host GLSL-to-SPIR-V compiler (glslangValidator or glslc); empty = autodetect")

function(playos_compile_spirv)
    cmake_parse_arguments(PARSE_ARGV 0 ARG "" "OUTPUT_DIR;OUTPUTS_VAR;TARGET_ENV" "SOURCES")

    if(NOT ARG_SOURCES)
        message(FATAL_ERROR "playos_compile_spirv: SOURCES is required")
    endif()
    if(NOT ARG_OUTPUT_DIR)
        message(FATAL_ERROR "playos_compile_spirv: OUTPUT_DIR is required")
    endif()
    if(NOT ARG_OUTPUTS_VAR)
        message(FATAL_ERROR "playos_compile_spirv: OUTPUTS_VAR is required")
    endif()

    set(_target_env "vulkan1.3")
    if(ARG_TARGET_ENV)
        set(_target_env "${ARG_TARGET_ENV}")
    endif()

    set(_compiler "")
    if(PLAYOS_SPIRV_COMPILER)
        set(_compiler "${PLAYOS_SPIRV_COMPILER}")
    elseif(DEFINED ENV{PLAYOS_SPIRV_COMPILER} AND NOT "$ENV{PLAYOS_SPIRV_COMPILER}" STREQUAL "")
        set(_compiler "$ENV{PLAYOS_SPIRV_COMPILER}")
    else()
        find_program(_playos_glslang NAMES glslangValidator)
        if(_playos_glslang)
            set(_compiler "${_playos_glslang}")
        else()
            find_program(_playos_glslc NAMES glslc)
            if(_playos_glslc)
                set(_compiler "${_playos_glslc}")
            endif()
        endif()
    endif()

    if(NOT _compiler)
        message(FATAL_ERROR
            "No GLSL-to-SPIR-V compiler found. Install glslang-tools "
            "(Ubuntu/Debian: sudo apt-get install glslang-tools, or run "
            "playos-refdistro/scripts/setup-ubuntu.sh), or pass "
            "-DPLAYOS_SPIRV_COMPILER=/path/to/glslangValidator (or glslc).")
    endif()
    if(NOT EXISTS "${_compiler}" OR IS_DIRECTORY "${_compiler}")
        message(FATAL_ERROR
            "PLAYOS_SPIRV_COMPILER '${_compiler}' is not an executable file.")
    endif()

    get_filename_component(_compiler_name "${_compiler}" NAME)
    if(_compiler_name MATCHES "glslc")
        set(_kind glslc)
    elseif(_compiler_name MATCHES "glslangValidator")
        set(_kind glslang)
    else()
        message(FATAL_ERROR
            "Unsupported GLSL-to-SPIR-V compiler '${_compiler_name}'. "
            "Use glslangValidator or glslc (set PLAYOS_SPIRV_COMPILER).")
    endif()

    if(IS_ABSOLUTE "${ARG_OUTPUT_DIR}")
        set(_outdir "${ARG_OUTPUT_DIR}")
    else()
        set(_outdir "${CMAKE_CURRENT_BINARY_DIR}/${ARG_OUTPUT_DIR}")
    endif()
    file(MAKE_DIRECTORY "${_outdir}")

    set(_outputs "")
    foreach(_src IN LISTS ARG_SOURCES)
        if(IS_ABSOLUTE "${_src}")
            set(_abs_src "${_src}")
        else()
            set(_abs_src "${CMAKE_CURRENT_SOURCE_DIR}/${_src}")
        endif()
        if(NOT EXISTS "${_abs_src}")
            message(FATAL_ERROR
                "playos_compile_spirv: shader source not found: ${_abs_src}")
        endif()

        get_filename_component(_name "${_abs_src}" NAME)
        set(_spv "${_outdir}/${_name}.spv")

        if(_kind STREQUAL "glslc")
            set(_cmd "${_compiler}" -c "--target-env=${_target_env}" -o "${_spv}" "${_abs_src}")
        else()
            set(_cmd "${_compiler}" -V --target-env "${_target_env}" -o "${_spv}" "${_abs_src}")
        endif()

        add_custom_command(
            OUTPUT "${_spv}"
            COMMAND ${_cmd}
            DEPENDS "${_abs_src}"
            COMMENT "Compiling ${_name} -> SPIR-V"
            VERBATIM)
        list(APPEND _outputs "${_spv}")
    endforeach()

    set(${ARG_OUTPUTS_VAR} "${_outputs}" PARENT_SCOPE)
endfunction()
