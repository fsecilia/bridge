# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

cmake_minimum_required(VERSION 3.31.6)

# Empty cache overrides leave selection to the environment of the running build, not the configure process.
if("${AAPT2}" STREQUAL "")
    set(AAPT2 "$ENV{BRIDGE_ANDROID_BUNDLE_AAPT2}")
endif()
if("${BUNDLETOOL}" STREQUAL "")
    set(BUNDLETOOL "$ENV{BRIDGE_ANDROID_BUNDLETOOL_JAR}")
endif()
if("${AAPT2}" STREQUAL "")
    message(FATAL_ERROR "Set BRIDGE_ANDROID_BUNDLE_AAPT2 to the extracted Maven AAPT2 executable (environment or CMake override)")
endif()
if("${BUNDLETOOL}" STREQUAL "")
    message(FATAL_ERROR "Set BRIDGE_ANDROID_BUNDLETOOL_JAR to the standalone bundletool JAR (environment or CMake override)")
endif()
find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
set(_args)
foreach(_description IN LISTS PRODUCER_TOOLS)
    list(APPEND _args --producer-tools "${_description}")
endforeach()
execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/bridge_android_bundle_tools.py"
    --aapt2 "${AAPT2}" --bundletool "${BUNDLETOOL}" --compile-api "${COMPILE_API}" ${_args}
    COMMAND_ERROR_IS_FATAL ANY)
