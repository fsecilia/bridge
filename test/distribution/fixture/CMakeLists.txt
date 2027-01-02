# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

cmake_minimum_required(VERSION 3.31.6)
project(BridgeDistributionFixture LANGUAGES NONE)
include("${BRIDGE_SOURCE_DIR}/cmake/BridgeDistribution.cmake")

if(NOT DEFINED FIXTURE_VERSION)
    set(FIXTURE_VERSION 0.1.0)
endif()
if(NOT DEFINED FIXTURE_REVISION)
    set(FIXTURE_REVISION 7)
endif()

if(FIXTURE_ROLE STREQUAL "producer")
    file(WRITE "${PROJECT_BINARY_DIR}/payload.txt" "${FIXTURE_PAYLOAD}")
    add_custom_target(fixture_package
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${PROJECT_BINARY_DIR}/dist"
        COMMAND "${CMAKE_COMMAND}" -E copy_if_different
            "${PROJECT_BINARY_DIR}/payload.txt" "${PROJECT_BINARY_DIR}/dist/example.zip"
        VERBATIM
    )
    if(FIXTURE_SKIP_MANIFEST)
        add_custom_target(fixture_distribution DEPENDS fixture_package)
        return()
    endif()
    bridge_add_distribution_target(
        TARGET fixture_distribution
        OUTPUT_DIRECTORY "${PROJECT_BINARY_DIR}/dist"
        PLATFORM windows-x64
        VERSION "${FIXTURE_VERSION}"
        RELEASE_REVISION "${FIXTURE_REVISION}"
        ARTIFACTS "windows-zip|example.zip"
        DEPENDS fixture_package
    )
elseif(FIXTURE_ROLE STREQUAL "coordinator")
    if(NOT DEFINED FIXTURE_EXPECTED_SOURCE)
        set(FIXTURE_EXPECTED_SOURCE "${PROJECT_SOURCE_DIR}")
    endif()
    set(_validation)
    if(FIXTURE_VALIDATOR)
        list(APPEND _validation VALIDATOR "${FIXTURE_VALIDATOR}"
            VALIDATION_ARGS --mode "${FIXTURE_VALIDATOR_MODE}")
    endif()
    set(_workflow)
    if(FIXTURE_WORKFLOW_LAUNCHER)
        list(APPEND _workflow WORKFLOW_BUILD_TREES
            "${FIXTURE_PRODUCER_DIR}|fixture-release|${FIXTURE_WORKFLOW_LAUNCHER}")
        set(FIXTURE_PRODUCER_DIR "")
    elseif(FIXTURE_HOST_WORKFLOW)
        # CMakePresets.json beside this file defines the host workflow.
        list(APPEND _workflow WORKFLOW_BUILD_TREES "${FIXTURE_PRODUCER_DIR}|fixture-host-release")
        set(FIXTURE_PRODUCER_DIR "")
    endif()
    set(_ordinary)
    if(FIXTURE_PRODUCER_DIR)
        list(APPEND _ordinary BUILD_TREES "${FIXTURE_PRODUCER_DIR}|fixture_distribution")
    endif()
    set(_prefix)
    if(FIXTURE_COMMAND_PREFIX)
        list(APPEND _prefix COMMAND_PREFIX "${FIXTURE_COMMAND_PREFIX}")
    endif()
    bridge_add_distribution_collection(
        TARGET fixture_distribution
        OUTPUT_DIRECTORY "${FIXTURE_OUTPUT_DIR}"
        EXPECTED_SOURCE "${FIXTURE_EXPECTED_SOURCE}"
        VERSION "${FIXTURE_VERSION}"
        RELEASE_REVISION "${FIXTURE_REVISION}"
        ${_ordinary}
        ${_workflow}
        ${_validation}
        ${_prefix}
    )
else()
    message(FATAL_ERROR "Unknown fixture role '${FIXTURE_ROLE}'")
endif()
