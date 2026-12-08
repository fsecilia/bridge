# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

include_guard(GLOBAL)

set(BRIDGE_ANDROID_BUNDLE_AAPT2 "" CACHE FILEPATH "Override for BRIDGE_ANDROID_BUNDLE_AAPT2 environment path")
set(BRIDGE_ANDROID_BUNDLETOOL_JAR "" CACHE FILEPATH "Override for BRIDGE_ANDROID_BUNDLETOOL_JAR environment path")

# Select explicit cache overrides or resolve the environment at invocation. Never cache environment defaults or
# select the newest installed tool. Unrelated platform targets need neither the tools nor configured Android producers.
function(bridge_add_android_bundle_tools_check)
    cmake_parse_arguments(PARSE_ARGV 0 ARG "" "TARGET;COMPILE_API" "PRODUCER_TOOLS")
    list(LENGTH ARG_PRODUCER_TOOLS _count)
    if(ARG_UNPARSED_ARGUMENTS OR ARG_KEYWORDS_MISSING_VALUES OR NOT ARG_TARGET OR
        NOT ARG_COMPILE_API MATCHES "^[1-9][0-9]*$" OR NOT _count EQUAL 2)
        message(FATAL_ERROR "bridge_add_android_bundle_tools_check requires TARGET, COMPILE_API and two PRODUCER_TOOLS")
    endif()
    # Resolve Python at invocation as well; this is a host tool, not a compiler or cross-toolchain dependency.
    add_custom_target("${ARG_TARGET}"
        COMMAND "${CMAKE_COMMAND}" "-DAAPT2=${BRIDGE_ANDROID_BUNDLE_AAPT2}"
            "-DBUNDLETOOL=${BRIDGE_ANDROID_BUNDLETOOL_JAR}" "-DCOMPILE_API=${ARG_COMPILE_API}"
            "-DPRODUCER_TOOLS=${ARG_PRODUCER_TOOLS}" "-DPython3_EXECUTABLE=${Python3_EXECUTABLE}"
            -P "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../scripts/bridge_android_bundle_tools.cmake"
        COMMENT "Checking Android bundle tools against the two native producer exports"
        VERBATIM USES_TERMINAL
    )
endfunction()
