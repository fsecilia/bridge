# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

cmake_minimum_required(VERSION 3.31.6)

foreach(_tool IN ITEMS AAPT2 BUNDLETOOL)
    if("${${_tool}}" STREQUAL "")
        if(_tool STREQUAL "AAPT2")
            message(FATAL_ERROR "Configure BRIDGE_ANDROID_BUNDLE_AAPT2 with the extracted Maven AAPT2 executable")
        else()
            message(FATAL_ERROR "Configure BRIDGE_ANDROID_BUNDLETOOL_JAR with the standalone bundletool JAR")
        endif()
    endif()
endforeach()
find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
set(_args)
foreach(_description IN LISTS PRODUCER_TOOLS)
    list(APPEND _args --producer-tools "${_description}")
endforeach()
execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/bridge_android_bundle_tools.py"
    --aapt2 "${AAPT2}" --bundletool "${BUNDLETOOL}" --compile-api "${COMPILE_API}" ${_args}
    COMMAND_ERROR_IS_FATAL ANY)
