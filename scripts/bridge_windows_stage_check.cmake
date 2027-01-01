# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

# CPack calls this after staging its input but before the package generator consumes it.
if(NOT IS_DIRECTORY "${CPACK_TEMPORARY_DIRECTORY}" OR NOT IS_DIRECTORY "${BRIDGE_WINDOWS_SIGNED_STAGE}")
    message(FATAL_ERROR "CPack did not provide the expected Windows packaging directories")
endif()
execute_process(
    COMMAND "${BRIDGE_WINDOWS_PACKAGING_PYTHON}" "${CMAKE_CURRENT_LIST_DIR}/bridge_windows_distribution.py"
        compare-stage "${BRIDGE_WINDOWS_SIGNED_STAGE}" "${CPACK_TEMPORARY_DIRECTORY}"
    COMMAND_ERROR_IS_FATAL ANY
)
