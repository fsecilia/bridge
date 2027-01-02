# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

include_guard(GLOBAL)

# Packages one shared signed install stage. Signing tools and Azure credentials are resolved only when this target runs.
function(bridge_add_windows_signed_packages)
    set(_single_value_args TARGET COMPONENT PACKAGE_NAME INSTALL_DIRECTORY OUTPUT_DIRECTORY STAGING_DIRECTORY
        EXPECTED_SUBJECT_FILE SIGNING_CA_FILE TIMESTAMP_CA_FILE)
    cmake_parse_arguments(PARSE_ARGV 0 ARG "" "${_single_value_args}" "FORMATS;OWNED;DEPENDS")
    if(ARG_UNPARSED_ARGUMENTS OR ARG_KEYWORDS_MISSING_VALUES OR NOT ARG_TARGET OR NOT ARG_COMPONENT OR
       NOT ARG_PACKAGE_NAME OR NOT ARG_INSTALL_DIRECTORY OR NOT ARG_OUTPUT_DIRECTORY OR NOT ARG_STAGING_DIRECTORY OR
       NOT ARG_FORMATS OR NOT ARG_OWNED)
        message(FATAL_ERROR "bridge_add_windows_signed_packages requires TARGET, COMPONENT, PACKAGE_NAME, "
            "INSTALL_DIRECTORY, OUTPUT_DIRECTORY, STAGING_DIRECTORY, FORMATS and OWNED")
    endif()
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    set(_arguments)
    if(ARG_EXPECTED_SUBJECT_FILE)
        list(APPEND _arguments --expected-subject-file "${ARG_EXPECTED_SUBJECT_FILE}")
    endif()
    if(ARG_SIGNING_CA_FILE)
        list(APPEND _arguments --ca-file "${ARG_SIGNING_CA_FILE}")
    endif()
    if(ARG_TIMESTAMP_CA_FILE)
        list(APPEND _arguments --timestamp-ca-file "${ARG_TIMESTAMP_CA_FILE}")
    endif()
    foreach(_format IN LISTS ARG_FORMATS)
        if(NOT _format STREQUAL "ZIP" AND NOT _format STREQUAL "NSIS64")
            message(FATAL_ERROR "Unsupported signed Windows format: ${_format}")
        endif()
        list(APPEND _arguments --format "${_format}")
    endforeach()
    foreach(_owned IN LISTS ARG_OWNED)
        list(APPEND _arguments --owned "${_owned}")
    endforeach()
    add_custom_target("${ARG_TARGET}"
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../scripts/bridge_windows_distribution.py"
            package --cmake "${CMAKE_COMMAND}" --cpack "${CMAKE_CPACK_COMMAND}"
            --build "${PROJECT_BINARY_DIR}" --config "$<CONFIG>" --component "${ARG_COMPONENT}"
            --name "${ARG_PACKAGE_NAME}" --install-directory "${ARG_INSTALL_DIRECTORY}"
            --output "${ARG_OUTPUT_DIRECTORY}" --staging "${ARG_STAGING_DIRECTORY}" ${_arguments}
        DEPENDS ${ARG_DEPENDS}
        COMMENT "Signing and verifying Windows distribution packages"
        USES_TERMINAL VERBATIM
    )
endfunction()
