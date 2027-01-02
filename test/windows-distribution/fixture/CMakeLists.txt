# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

cmake_minimum_required(VERSION 3.31.6)
project(BridgeWindowsDistributionFixture VERSION 1.2.0 LANGUAGES NONE)
include("${BRIDGE_SOURCE_DIR}/cmake/BridgeWindowsDistribution.cmake")
include("${BRIDGE_SOURCE_DIR}/cmake/BridgeDistribution.cmake")

install(FILES "${FIXTURE_INPUT}/application.exe" "${FIXTURE_INPUT}/runtime.dll" "${FIXTURE_INPUT}/asset.txt"
    DESTINATION "." COMPONENT standalone)
set(CPACK_PACKAGE_NAME "Fixture")
set(CPACK_PACKAGE_FILE_NAME "fixture-windows")
set(CPACK_GENERATOR "ZIP;NSIS64")
set(CPACK_INSTALL_CMAKE_PROJECTS "${PROJECT_BINARY_DIR};${PROJECT_NAME};standalone;/")
set(CPACK_NSIS_IGNORE_LICENSE_PAGE ON)
include(CPack)
set(_subject_pin)
if(FIXTURE_SUBJECT_FILE)
    list(APPEND _subject_pin EXPECTED_SUBJECT_FILE "${FIXTURE_SUBJECT_FILE}")
endif()
if(FIXTURE_CA_FILE)
    list(APPEND _subject_pin SIGNING_CA_FILE "${FIXTURE_CA_FILE}" TIMESTAMP_CA_FILE "${FIXTURE_CA_FILE}")
endif()
bridge_add_windows_signed_packages(
    TARGET signed_packages
    COMPONENT standalone
    PACKAGE_NAME fixture-windows
    INSTALL_DIRECTORY Fixture
    OUTPUT_DIRECTORY "${PROJECT_BINARY_DIR}/dist"
    STAGING_DIRECTORY "${PROJECT_BINARY_DIR}/staging"
    FORMATS ${FIXTURE_FORMATS}
    OWNED application.exe
    ${_subject_pin}
)
set(_artifacts "windows-zip|fixture-windows.zip")
if("NSIS64" IN_LIST FIXTURE_FORMATS)
    list(APPEND _artifacts "windows-installer|fixture-windows.exe")
endif()
bridge_add_distribution_target(
    TARGET distribution
    PLATFORM windows-x64
    VERSION "${PROJECT_VERSION}" RELEASE_REVISION 7
    OUTPUT_DIRECTORY "${PROJECT_BINARY_DIR}/dist"
    ARTIFACTS ${_artifacts}
    DEPENDS signed_packages
)
