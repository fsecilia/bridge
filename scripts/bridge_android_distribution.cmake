# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

cmake_minimum_required(VERSION 3.31.6)

# Invalidate the previous publication even if Python cannot be found. The Python coordinator owns staging and
# publishes its completion manifest last. Never remove anything outside the two explicitly owned final files.
if(IS_SYMLINK "${OUTPUT_DIRECTORY}" OR NOT IS_ABSOLUTE "${OUTPUT_DIRECTORY}" OR
   NOT ARTIFACT_FILENAME MATCHES "^[A-Za-z0-9_.+-]+\\.aab$")
    message(FATAL_ERROR "Android distribution requires an absolute, non-symlink publication directory and a simple AAB filename")
endif()
file(REMOVE "${OUTPUT_DIRECTORY}/manifest.json")
file(REMOVE "${OUTPUT_DIRECTORY}/${ARTIFACT_FILENAME}")
if(DEFINED ARGS_FILE)
    if(DEFINED ARGS)
        message(FATAL_ERROR "Android distribution accepts either ARGS or ARGS_FILE, not both")
    endif()
    file(STRINGS "${ARGS_FILE}" ARGS ENCODING UTF-8)
elseif(NOT DEFINED ARGS)
    message(FATAL_ERROR "Android distribution requires ARGS or ARGS_FILE")
endif()
find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/bridge_android_distribution.py"
    --output "${OUTPUT_DIRECTORY}" --filename "${ARTIFACT_FILENAME}" ${ARGS} COMMAND_ERROR_IS_FATAL ANY)
