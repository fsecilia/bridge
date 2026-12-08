# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

include("${PROJECT_SOURCE_DIR}/cmake/BridgeAndroidPackaging.cmake")

# Isolated test projects cannot see Canon functions loaded by the parent configure. Pass the actual Canon module
# location, whether the parent used a vendored subdirectory or an installed package.
if(DEFINED Canon_SOURCE_DIR AND EXISTS "${Canon_SOURCE_DIR}/cmake/Canon.cmake")
    set(_bridge_canon_module "${Canon_SOURCE_DIR}/cmake/Canon.cmake")
elseif(DEFINED Canon_DIR AND EXISTS "${Canon_DIR}/Canon.cmake")
    set(_bridge_canon_module "${Canon_DIR}/Canon.cmake")
else()
    message(FATAL_ERROR "Bridge tests cannot locate the Canon module used by the parent build")
endif()

# Canon resolves Bridge's optional SDL test dependency from external/sdl3.
# The Android APK also requires SDL Java sources, so the test needs the subtree.
set(_bridge_sdl_source_dir "${PROJECT_SOURCE_DIR}/external/sdl3")
if(DEFINED BRIDGE_SDL_SOURCE_DIR AND NOT "${BRIDGE_SDL_SOURCE_DIR}" STREQUAL "")
    message(FATAL_ERROR
        "BRIDGE_SDL_SOURCE_DIR is no longer supported; initialize the SDL "
        "submodule at ${_bridge_sdl_source_dir}"
    )
endif()

# Registers a test that runs a CMake script on the host. Each DEFINITIONS entry
# is passed to the script as -D<entry>.
#
#   _bridge_add_script_test(<name> SCRIPT <file> LABELS <label>... [TIMEOUT <seconds>]
#                           [DEFINITIONS <VAR>=<value>...])
function(_bridge_add_script_test NAME)
    cmake_parse_arguments(PARSE_ARGV 1 ARG "" "SCRIPT;TIMEOUT" "LABELS;DEFINITIONS")
    if(ARG_UNPARSED_ARGUMENTS OR NOT ARG_SCRIPT OR NOT ARG_LABELS)
        message(FATAL_ERROR "_bridge_add_script_test(${NAME}): SCRIPT and LABELS are required")
    endif()

    set(_definitions "")
    foreach(_definition IN LISTS ARG_DEFINITIONS)
        list(APPEND _definitions "-D${_definition}")
    endforeach()
    add_test(NAME "${NAME}" COMMAND "${CMAKE_COMMAND}" ${_definitions} -P "${ARG_SCRIPT}")
    set_tests_properties("${NAME}" PROPERTIES LABELS "${ARG_LABELS}")
    if(ARG_TIMEOUT)
        set_tests_properties("${NAME}" PROPERTIES TIMEOUT "${ARG_TIMEOUT}")
    endif()
endfunction()

# Check both manifest values on the host without an Android SDK or device.
_bridge_add_script_test(
    bridge.packaging.android-debuggable-manifest
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/android-debuggable-manifest.cmake"
    LABELS packaging android
    DEFINITIONS
        "BRIDGE_ANDROID_MANIFEST_TEMPLATE=${PROJECT_SOURCE_DIR}/cmake/BridgeAndroidManifest.xml.in"
        "BRIDGE_ANDROID_MANIFEST_TEST_DIRECTORY=${CMAKE_CURRENT_BINARY_DIR}/android-manifest-debuggable"
)

# Check every application category, and its absence, on the host.
_bridge_add_script_test(
    bridge.packaging.android-application-category-manifest
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/android-application-category-manifest.cmake"
    LABELS packaging android
    DEFINITIONS
        "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
        "BRIDGE_ANDROID_MANIFEST_TEST_DIRECTORY=${CMAKE_CURRENT_BINARY_DIR}/android-manifest-category"
)

_bridge_add_script_test(
    bridge.packaging.android-sdk-policy
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/android-sdk-policy/check.cmake"
    LABELS packaging android configure
    DEFINITIONS
        "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
        "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/android-sdk-policy"
)

_bridge_add_script_test(
    bridge.win32.environment.discovery
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/win32-environment.cmake"
    LABELS win32 environment
    DEFINITIONS
        "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
        "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/win32-environment"
)

_bridge_add_script_test(
    bridge.win32.host.launch
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/win32-host/check.cmake"
    LABELS win32 runner
    DEFINITIONS
        "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
        "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/win32-host"
        "BRIDGE_TEST_GENERATOR=${CMAKE_GENERATOR}"
        "BRIDGE_TEST_CONFIGURATION=$<CONFIG>"
)
_bridge_add_script_test(
    bridge.win32.runtime.discovery
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/win32-host/runtime-discovery.cmake"
    LABELS win32 runtime
    DEFINITIONS
        "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
        "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/win32-runtime-discovery"
)

# The Steam Runtime SDK executor has no Podman dependency during its isolated argument and failure-contract tests.
foreach(_case IN ITEMS arguments shell floating-image missing-podman podman-error prefix-inside-workspace prefix-contains-workspace)
    _bridge_add_script_test(
        "bridge.runner.steamrt4.${_case}"
        SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/steamrt4-sdk/check.cmake"
        LABELS runner steamrt4
        DEFINITIONS
            "BRIDGE_STEAMRT4_RUNNER=${PROJECT_SOURCE_DIR}/runner/bridge-steamrt4-sdk.sh"
            "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/steamrt4-${_case}"
            "BRIDGE_STEAMRT4_CASE=${_case}"
    )
endforeach()

# The developer-facing launcher reads environment configuration and delegates to the same Podman runner.
foreach(_case IN ITEMS command shell prefix missing-image image-file invalid-image-file override podman-error)
    _bridge_add_script_test(
        "bridge.runner.steamrt4-launcher.${_case}"
        SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/steamrt4-sdk/check-launcher.cmake"
        LABELS runner steamrt4
        DEFINITIONS
            "BRIDGE_STEAMRT4_LAUNCHER=${PROJECT_SOURCE_DIR}/runner/bridge-steamrt4.sh"
            "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/steamrt4-launcher-${_case}"
            "BRIDGE_STEAMRT4_CASE=${_case}"
    )
endforeach()

# Running a packaged artifact under SteamLinuxRuntime_4, with and without gdbserver, against a fake runtime.
_bridge_add_script_test(
    bridge.steamrt4.run
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/steamrt4-run/check.cmake"
    LABELS steamrt4 runner
    DEFINITIONS
        "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
        "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/steamrt4-run"
)

# SDK-only presets are hidden on the host and offered inside the container, through the runner's marker variable.
_bridge_add_script_test(
    bridge.steamrt4.preset-visibility
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/steamrt4-sdk/check-presets.cmake"
    LABELS steamrt4 configure
    DEFINITIONS "BRIDGE_PRESET_ROOT=${PROJECT_SOURCE_DIR}"
)

# These probe the published os-release contract without needing an SDK image or a working Podman installation.
foreach(_case IN ITEMS sdk host runtime wrong-version missing-variant missing-file)
    _bridge_add_script_test(
        "bridge.steamrt4.sdk-identity.${_case}"
        SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/steamrt4-sdk/check-sdk.cmake"
        LABELS steamrt4 configure
        DEFINITIONS
            "BRIDGE_STEAMRT4_MODULE=${PROJECT_SOURCE_DIR}/cmake/BridgeSteamRT4.cmake"
            "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/steamrt4-sdk-${_case}"
            "BRIDGE_STEAMRT4_CASE=${_case}"
    )
endforeach()

# Runner tests drive each runner script against fake adb or Wine executables,
# so they run on any host. Each takes a test name and the mode its script runs.

function(_bridge_add_android_runner_test NAME MODE)
    _bridge_add_script_test(
        "bridge.runner.android.${NAME}"
        SCRIPT "${PROJECT_SOURCE_DIR}/runner/android-test.cmake"
        LABELS runner android
        DEFINITIONS
            "BRIDGE_ANDROID_RUNNER=${PROJECT_SOURCE_DIR}/runner/bridge-android.sh"
            "BRIDGE_ANDROID_RUNNER_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/android-runner-${NAME}"
            "BRIDGE_ANDROID_RUNNER_TEST_MODE=${MODE}"
    )
endfunction()

function(_bridge_add_android_app_runner_test NAME MODE)
    _bridge_add_script_test(
        "bridge.runner.android-app.${NAME}"
        SCRIPT "${PROJECT_SOURCE_DIR}/runner/android-app-test.cmake"
        LABELS runner android
        DEFINITIONS
            "BRIDGE_ANDROID_APP_RUNNER=${PROJECT_SOURCE_DIR}/runner/bridge-android-app.sh"
            "BRIDGE_ANDROID_APP_RUNNER_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/android-app-runner-${NAME}"
            "BRIDGE_ANDROID_APP_RUNNER_TEST_MODE=${MODE}"
    )
endfunction()

function(_bridge_add_android_activity_runner_test NAME MODE)
    _bridge_add_script_test(
        "bridge.runner.android-activity.${NAME}"
        SCRIPT "${PROJECT_SOURCE_DIR}/runner/android-activity-test.cmake"
        LABELS runner android
        DEFINITIONS
            "BRIDGE_ANDROID_ACTIVITY_RUNNER=${PROJECT_SOURCE_DIR}/runner/bridge-android-activity-test.sh"
            "BRIDGE_ACTIVITY_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/android-activity-${NAME}"
            "BRIDGE_ACTIVITY_TEST_MODE=${MODE}"
    )
endfunction()

# Extra arguments add labels and definitions, for the Wayland variants.
function(_bridge_add_win32_runner_test NAME MODE)
    cmake_parse_arguments(PARSE_ARGV 2 ARG "" "" "LABELS;DEFINITIONS")
    _bridge_add_script_test(
        "bridge.runner.win32.${NAME}"
        SCRIPT "${PROJECT_SOURCE_DIR}/runner/test.cmake"
        LABELS runner win32 ${ARG_LABELS}
        DEFINITIONS
            "BRIDGE_RUNNER=${PROJECT_SOURCE_DIR}/runner/bridge-win32.sh"
            "BRIDGE_RUNNER_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/runner-${NAME}"
            "BRIDGE_RUNNER_TEST_MODE=${MODE}"
            ${ARG_DEFINITIONS}
    )
endfunction()

function(_bridge_add_execution_specimen PROFILE)
    set(options REMOTE)
    set(one_value_args ANDROID_SERIAL)
    cmake_parse_arguments(PARSE_ARGV 1 ARG "${options}" "${one_value_args}" "")

    set(BRIDGE_EXECUTION_PROFILE "${PROFILE}")
    set(BRIDGE_EXPECT_TEST_EMULATOR FALSE)
    if(ARG_REMOTE)
        set(BRIDGE_REMOTE_EXECUTION TRUE)
    else()
        set(BRIDGE_REMOTE_EXECUTION FALSE)
    endif()
    set(BRIDGE_EXECUTION_ANDROID_SERIAL "${ARG_ANDROID_SERIAL}")
    add_subdirectory(execution)
endfunction()

function(_bridge_add_emulated_execution_specimen)
    # This probe needs a second toolchain context. Build that tree from the
    # normal build graph so CTest only executes already-built artifacts.
    set(_bridge_binary_dir "${CMAKE_CURRENT_BINARY_DIR}/execution-emulated")
    set(_bridge_configure_command
        "${CMAKE_COMMAND}"
        -S "${CMAKE_CURRENT_SOURCE_DIR}/execution"
        -B "${_bridge_binary_dir}"
        -G "${CMAKE_GENERATOR}"
        "--toolchain=${CMAKE_CURRENT_SOURCE_DIR}/execution/emulated-toolchain.cmake"
        "-DBRIDGE_EXECUTION_PROFILE=emulated"
        "-DBRIDGE_EXPECT_TEST_EMULATOR=TRUE"
        "-DBRIDGE_REMOTE_EXECUTION=FALSE"
        "-DCMAKE_CXX_COMPILER=${CMAKE_CXX_COMPILER}"
    )
    if(NOT "${CMAKE_BUILD_TYPE}" STREQUAL "")
        list(APPEND _bridge_configure_command "-DCMAKE_BUILD_TYPE=${CMAKE_BUILD_TYPE}")
    endif()

    get_property(_bridge_multi_config GLOBAL PROPERTY GENERATOR_IS_MULTI_CONFIG)
    if(_bridge_multi_config)
        set(_bridge_build_config --config "$<CONFIG>")
    else()
        set(_bridge_build_config)
    endif()

    add_custom_target(
        bridge_execution_emulated ALL
        COMMAND ${_bridge_configure_command}
        COMMAND "${CMAKE_COMMAND}" --build "${_bridge_binary_dir}" ${_bridge_build_config}
        COMMENT "Building Bridge synthetic cross-execution specimen"
        VERBATIM
    )

    _bridge_add_script_test(
        bridge.integration.execution.emulated
        SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/execution/verify-emulated.cmake"
        LABELS integration execution emulated
        TIMEOUT 120
        DEFINITIONS
            "BRIDGE_EMULATED_BINARY_DIR=${_bridge_binary_dir}"
            "BRIDGE_EMULATED_CONFIG=$<CONFIG>"
    )
endfunction()

enable_language(CXX)

if(WIN32)
    add_subdirectory(win32-runtime)
endif()

add_subdirectory(canon)
add_subdirectory(native-test)
add_subdirectory(win32-install)

_bridge_add_win32_runner_test(output output)
_bridge_add_win32_runner_test(exit-status exit)
_bridge_add_win32_runner_test(anchor-reuse anchor)

# The Wayland selection tests use a real Unix-domain socket inode. Build the
# fixture in the native Linux graph, never from inside CTest.
if(CMAKE_HOST_SYSTEM_NAME STREQUAL "Linux" AND NOT CMAKE_CROSSCOMPILING)
    add_executable(bridge_win32_wayland_socket_fixture win32-wayland-socket.cpp)
    target_compile_features(bridge_win32_wayland_socket_fixture PRIVATE cxx_std_26)

    foreach(_mode IN ITEMS
        wayland
        wayland-absolute
        wayland-native-only
        wayland-unavailable
        wayland-missing-runtime
        wayland-unavailable-no-x11
    )
        _bridge_add_win32_runner_test(
            "${_mode}" "${_mode}"
            LABELS wayland
            DEFINITIONS "BRIDGE_RUNNER_TEST_SOCKET_FIXTURE=$<TARGET_FILE:bridge_win32_wayland_socket_fixture>"
        )
    endforeach()
endif()

# Exercise isolated Wine validation sessions without requiring Wine to be installed.
if(CMAKE_HOST_SYSTEM_NAME STREQUAL "Linux" AND NOT CMAKE_CROSSCOMPILING)
    foreach(_mode IN ITEMS success keep failure wrong-driver no-wayland)
        _bridge_add_script_test(
            "bridge.validation.wine.${_mode}"
            SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/wine-validation/check.cmake"
            LABELS validation wine
            DEFINITIONS
                "BRIDGE_WINE_VALIDATION_SCRIPT=${PROJECT_SOURCE_DIR}/runner/bridge-wine-validation.sh"
                "BRIDGE_WINE_VALIDATION_FIXTURE=$<TARGET_FILE:bridge_win32_wayland_socket_fixture>"
                "BRIDGE_WINE_VALIDATION_DIRECTORY=${CMAKE_CURRENT_BINARY_DIR}/wine-validation"
                "BRIDGE_WINE_VALIDATION_CASE=${_mode}"
        )
    endforeach()
endif()

_bridge_add_android_runner_test(output output)
_bridge_add_android_runner_test(arguments arguments)
_bridge_add_android_runner_test(exit-status exit)
_bridge_add_android_runner_test(device-selection selection)
_bridge_add_android_runner_test(staging staging)

foreach(_mode IN ITEMS pass fail no-start duplicate timeout install-failure)
    _bridge_add_android_activity_runner_test("${_mode}" "${_mode}")
endforeach()

_bridge_add_android_app_runner_test(run run)
_bridge_add_android_app_runner_test(install-failure install-failure)
_bridge_add_android_app_runner_test(device-selection selection)

# Version constraints, strict provider requests, Android source policy, and missing requirements are checked
# independently of actual SDL binaries. Installed-package integration is covered by real consumer builds.
foreach(_case IN ITEMS
    valid too-new upper-exclusive changed-source invalid-provider invalid-runtime missing-canon
    missing-provider preprovided-installed missing-vendored android-installed android-missing-source)
    _bridge_add_script_test(
        "bridge.sdl.requirement.${_case}"
        SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/sdl/check.cmake"
        LABELS sdl configure
        DEFINITIONS
            "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
            "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/sdl-requirement-${_case}"
            "BRIDGE_GENERATOR=${CMAKE_GENERATOR}"
            "BRIDGE_MAKE_PROGRAM=${CMAKE_MAKE_PROGRAM}"
            "BRIDGE_CANON_MODULE=${_bridge_canon_module}"
            "BRIDGE_SDL_CASE=${_case}"
    )
endforeach()

# On Android, one device lookup serves every on-device test. The profile names
# the build in test names: android-arm64 or android-x86_64.
if(ANDROID)
    if(CMAKE_ANDROID_ARCH_ABI STREQUAL "arm64-v8a")
        set(_bridge_android_profile android-arm64)
    else()
        set(_bridge_android_profile "android-${CMAKE_ANDROID_ARCH_ABI}")
    endif()

    if(BRIDGE_ANDROID_RUNTIME_AVAILABLE)
        _bridge_find_android_device(
            "${BRIDGE_ADB_EXECUTABLE}"
            "${CMAKE_ANDROID_ARCH_ABI}"
            _bridge_android_device_available
            _bridge_android_serial
            _bridge_android_device_reason
        )
    else()
        set(_bridge_android_device_available FALSE)
        set(_bridge_android_device_reason "${BRIDGE_ANDROID_RUNTIME_UNAVAILABLE_REASON}")
    endif()

    if(_bridge_android_device_available)
        message(
            STATUS
            "Bridge Android ${CMAKE_ANDROID_ARCH_ABI} execution integration: enabled (${_bridge_android_serial})"
        )
        _bridge_add_execution_specimen(
            "${_bridge_android_profile}"
            REMOTE
            ANDROID_SERIAL "${_bridge_android_serial}"
        )
    else()
        message(STATUS "Bridge Android ${CMAKE_ANDROID_ARCH_ABI} execution integration: disabled")
        message(STATUS "  ${_bridge_android_device_reason}")
    endif()
elseif(WIN32 AND CMAKE_CROSSCOMPILING)
    message(STATUS "Bridge Win32 execution integration: enabled")
    _bridge_add_execution_specimen(win32)
elseif(CMAKE_CROSSCOMPILING)
    message(
        STATUS
        "Bridge execution integration: disabled for unsupported cross target ${CMAKE_SYSTEM_NAME}"
    )
else()
    message(STATUS "Bridge native execution integration: enabled")
    _bridge_add_execution_specimen(native)
    _bridge_add_emulated_execution_specimen()
endif()

if(ANDROID AND CMAKE_ANDROID_ARCH_ABI MATCHES "^(x86_64|arm64-v8a)$")
    set(_bridge_graphics_target_api 36)
    set(_bridge_graphics_compile_api 36)
    _bridge_find_android_packaging_environment(
        "${_bridge_graphics_compile_api}"
        _bridge_android_packaging_available
        _bridge_android_jar
        _bridge_aapt2
        _bridge_d8
        _bridge_zipalign
        _bridge_apksigner
        _bridge_javac
        _bridge_jar
        _bridge_keytool
        _bridge_zip
        _bridge_android_packaging_reason
    )

    if(_bridge_android_packaging_available AND EXISTS "${_bridge_sdl_source_dir}/CMakeLists.txt")
        message(STATUS "Bridge Android graphics APK: enabled")
        set(BRIDGE_ANDROID_GRAPHICS_SDL_SOURCE_DIR "${_bridge_sdl_source_dir}")
        add_subdirectory(android-graphics)

        if(_bridge_android_device_available)
            message(STATUS "Bridge Android graphics integration test: enabled (${_bridge_android_serial})")
            _bridge_add_script_test(
                "bridge.integration.graphics.${_bridge_android_profile}"
                SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/android-graphics/test.cmake"
                LABELS integration android graphics
                TIMEOUT 120
                DEFINITIONS
                    "BRIDGE_APK=${BRIDGE_ANDROID_GRAPHICS_APK}"
                    "BRIDGE_ADB_EXECUTABLE=${BRIDGE_ADB_EXECUTABLE}"
                    "BRIDGE_ANDROID_SERIAL=${_bridge_android_serial}"
            )
        else()
            message(STATUS "Bridge Android graphics integration test: disabled")
            message(STATUS "  ${_bridge_android_device_reason}")
        endif()
    else()
        message(STATUS "Bridge Android graphics APK: disabled")
        if(NOT _bridge_android_packaging_available)
            message(STATUS "  ${_bridge_android_packaging_reason}")
        endif()
        if(NOT EXISTS "${_bridge_sdl_source_dir}/CMakeLists.txt")
            message(STATUS "  SDL source tree not found at ${_bridge_sdl_source_dir}; initialize its submodule")
        endif()
        message(STATUS "Bridge Android graphics integration test: disabled")
    endif()
endif()

# Host-only icon validation and packaging checks do not need platform SDKs.
find_package(Python3 COMPONENTS Interpreter QUIET)
if(Python3_Interpreter_FOUND)
    add_test(
        NAME bridge.icons.packaging
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/icons/test_icons.py"
    )
    set_tests_properties(bridge.icons.packaging PROPERTIES LABELS "icons;packaging")
else()
    message(WARNING "Bridge icon packaging tests unavailable: host Python 3 was not found")
endif()

# Publication transactions use real POSIX filesystems and process locks, without SDKs.
if(CMAKE_HOST_UNIX AND Python3_Interpreter_FOUND)
    add_test(NAME bridge.distribution.publication
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/distribution/test_publish.py")
    set_tests_properties(bridge.distribution.publication PROPERTIES LABELS "distribution;packaging;integration")
    add_test(NAME bridge.distribution.inputs
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/distribution/test_inputs.py")
    set_tests_properties(bridge.distribution.inputs PROPERTIES LABELS "distribution;packaging;integration")
    find_program(_bridge_distribution_ninja ninja NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
    find_program(_bridge_distribution_cc cc NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
    if(_bridge_distribution_ninja AND _bridge_distribution_cc)
        add_test(NAME bridge.distribution.ninja
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/distribution/test_ninja.py")
        set_tests_properties(bridge.distribution.ninja PROPERTIES LABELS "distribution;packaging;integration")
    else()
        message(WARNING "Bridge Ninja freshness tests unavailable: host Ninja and C compiler are required")
    endif()
elseif(CMAKE_HOST_UNIX)
    message(WARNING "Bridge publication tests unavailable: host Python 3 was not found")
endif()

# Exercise the host build graph with real Java/ZIP tools and controlled Android packaging tool doubles.
if(CMAKE_HOST_UNIX AND Python3_Interpreter_FOUND)
    foreach(_tool IN ITEMS javac jar keytool zip ninja)
        find_program(_bridge_package_${_tool} "${_tool}" NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
    endforeach()
    if(_bridge_package_javac AND _bridge_package_jar AND _bridge_package_keytool AND _bridge_package_zip
        AND _bridge_package_ninja)
        add_test(NAME bridge.packaging.android-build-graph
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/android-package/test_package.py"
                "${CMAKE_COMMAND}" PackagingTest)
        set_tests_properties(bridge.packaging.android-build-graph PROPERTIES LABELS "android;packaging;integration")
        # Real ELF tests need host Clang/LLD and LLVM objcopy, but not an Android sysroot or device.
        set(_native_tool_hints)
        if(ANDROID)
            get_filename_component(_native_tool_hints "${CMAKE_CXX_COMPILER}" DIRECTORY)
        endif()
        foreach(_tool IN ITEMS clang ld.lld llvm-objcopy)
            find_program(_bridge_native_${_tool} "${_tool}" HINTS ${_native_tool_hints} NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
        endforeach()
        if(_bridge_native_clang AND _bridge_native_ld.lld AND _bridge_native_llvm-objcopy)
            add_test(NAME bridge.packaging.android-native-producer
                COMMAND "${CMAKE_COMMAND}" -E env
                    "BRIDGE_TEST_CLANG=${_bridge_native_clang}" "BRIDGE_TEST_OBJCOPY=${_bridge_native_llvm-objcopy}"
                    "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/android-package/test_package.py"
                    "${CMAKE_COMMAND}" NativeProducerTest)
            set_tests_properties(bridge.packaging.android-native-producer PROPERTIES LABELS "android;packaging;integration")
        else()
            message(WARNING "Bridge Android native producer integration test unavailable: host Clang, LLD and LLVM objcopy are required")
        endif()

    else()
        message(WARNING "Bridge Android packaging graph test unavailable: host JDK, ZIP and Ninja are required")
    endif()
endif()

# Upload-key administration uses host tools, not the Android SDK or a device.
if(CMAKE_HOST_UNIX)
    find_program(_bridge_upload_java java NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
    find_program(_bridge_upload_keytool keytool NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
    if(Python3_Interpreter_FOUND AND _bridge_upload_java AND _bridge_upload_keytool)
        add_test(NAME bridge.android.upload-key
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/android-upload-key/test_upload_key.py")
        set_tests_properties(bridge.android.upload-key PROPERTIES LABELS "android;packaging;signing")
        find_program(_bridge_upload_jarsigner jarsigner NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
        if(_bridge_upload_jarsigner)
            add_test(NAME bridge.android.bundle-signature
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/android-bundle-signature/test_bundle_signature.py")
            set_tests_properties(bridge.android.bundle-signature PROPERTIES LABELS "android;packaging;signing")
            add_test(NAME bridge.android.bundle-install
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/android-bundle-install/test_bundle_install.py")
            set_tests_properties(bridge.android.bundle-install PROPERTIES LABELS "android;packaging;integration")
        else()
            message(WARNING "Bridge bundle signature integration tests unavailable: host jarsigner is required")
        endif()
    else()
        message(WARNING "Bridge upload-key integration tests unavailable: host Python 3 and JDK are required")
    endif()
else()
    message(STATUS "Bridge upload-key integration tests unavailable: private Windows ACL enforcement is not implemented")
endif()

# Platform-neutral applications. The desktop fixture builds and runs real
# programs; on Android, the graphics APK above is packaged through the same API.
if(NOT ANDROID)
    if(Python3_Interpreter_FOUND)
        add_subdirectory(application)
    else()
        message(WARNING "Bridge application tests unavailable: host Python 3 was not found for icon fixtures")
    endif()
endif()

_bridge_add_script_test(
    bridge.application.stage-directory
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/application/stage-directory.cmake"
    LABELS application
    DEFINITIONS
        "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
        "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/application-stage-directory"
)

# Exercise Linux installation using built SDL, imported SDL, and an opt-out.
# The installed set must always include the main library and an unrelated imported runtime.
if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND NOT CMAKE_CROSSCOMPILING AND Python3_Interpreter_FOUND)
    _bridge_add_script_test(
        bridge.application.linux-install
        SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/application/linux-install/check.cmake"
        LABELS application integration packaging linux
        TIMEOUT 120
        DEFINITIONS
            "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
            "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/application-linux-install"
            "BRIDGE_GENERATOR=${CMAKE_GENERATOR}"
            "BRIDGE_MAKE_PROGRAM=${CMAKE_MAKE_PROGRAM}"
            "BRIDGE_PYTHON3=${Python3_EXECUTABLE}"
            "BRIDGE_CANON_MODULE=${_bridge_canon_module}"
    )
endif()

# Configures a fixture that must fail. Argument checks do not depend on the
# target, so fixtures configure for the host by default and need no compiler.
# TARGET_PLATFORM fixtures configure with this build's toolchain and compiler,
# for checks that only exist on the target platform.
function(_bridge_add_configure_failure_test NAME EXPECTED_ERROR)
    cmake_parse_arguments(PARSE_ARGV 2 ARG "TARGET_PLATFORM" "" "")
    set(_platform_definitions "")
    if(ARG_TARGET_PLATFORM)
        set(_platform_definitions
            "BRIDGE_TOOLCHAIN_FILE=${CMAKE_TOOLCHAIN_FILE}"
            "BRIDGE_CXX_COMPILER=${CMAKE_CXX_COMPILER}"
        )
    endif()
    _bridge_add_script_test(
        "bridge.application.errors.${NAME}"
        SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/application/configure-failure.cmake"
        LABELS application configure
        DEFINITIONS
            "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
            "BRIDGE_FIXTURE=${CMAKE_CURRENT_SOURCE_DIR}/application/errors/${NAME}"
            "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/application-errors/${NAME}"
            "BRIDGE_GENERATOR=${CMAKE_GENERATOR}"
            "BRIDGE_MAKE_PROGRAM=${CMAKE_MAKE_PROGRAM}"
            "BRIDGE_CANON_MODULE=${_bridge_canon_module}"
            ${_platform_definitions}
            "BRIDGE_EXPECTED_ERROR=${EXPECTED_ERROR}"
    )
endfunction()

_bridge_add_configure_failure_test(
    icon-color
    "bridge_add_sdl_application(): ICON_DIRECTORY requires ADAPTIVE_ICON_BACKGROUND_COLOR"
)
_bridge_add_configure_failure_test(
    application-category
    "bridge_add_sdl_application(): APPLICATION_CATEGORY 'games' is not an Android application category; use one of: accessibility, audio, game, image, maps, news, productivity, social, video"
)
_bridge_add_configure_failure_test(
    main-static
    "MAIN_TARGET 'game_main' must be a shared library on every platform"
)
_bridge_add_configure_failure_test(
    missing-canon
    "bridge_require_sdl(): load Canon before resolving SDL"
)
if(NOT ANDROID)
    _bridge_add_configure_failure_test(
        shared-directory
        "'second' shares output directory"
        TARGET_PLATFORM
    )
endif()
if(WIN32)
    _bridge_add_configure_failure_test(
        win32-icon-in-function
        "RC is not enabled, and it cannot be enabled from inside add_icon()"
        TARGET_PLATFORM
    )
endif()

_bridge_add_script_test(
    bridge.distribution.collection
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/distribution/check.cmake"
    LABELS distribution packaging
    TIMEOUT 120
    DEFINITIONS
        "BRIDGE_SOURCE_DIR=${PROJECT_SOURCE_DIR}"
        "BRIDGE_TEST_BINARY_DIR=${CMAKE_CURRENT_BINARY_DIR}/distribution-lifecycle"
)
