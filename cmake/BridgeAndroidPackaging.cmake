# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

include_guard(GLOBAL)

include("${CMAKE_CURRENT_LIST_DIR}/BridgeSDL.cmake")
include("${CMAKE_CURRENT_LIST_DIR}/BridgeAndroidEnvironment.cmake")
include("${CMAKE_CURRENT_LIST_DIR}/BridgeApplicationIcons.cmake")

function(
    _bridge_find_android_packaging_environment
    COMPILE_API
    OUT_AVAILABLE
    OUT_ANDROID_JAR
    OUT_AAPT2
    OUT_D8
    OUT_ZIPALIGN
    OUT_APKSIGNER
    OUT_JAVAC
    OUT_JAR
    OUT_KEYTOOL
    OUT_ZIP
    OUT_REASON
)
    foreach(_out IN ITEMS
        "${OUT_ANDROID_JAR}"
        "${OUT_AAPT2}"
        "${OUT_D8}"
        "${OUT_ZIPALIGN}"
        "${OUT_APKSIGNER}"
        "${OUT_JAVAC}"
        "${OUT_JAR}"
        "${OUT_KEYTOOL}"
        "${OUT_ZIP}"
    )
        set(${_out} "" PARENT_SCOPE)
    endforeach()
    set(${OUT_AVAILABLE} FALSE PARENT_SCOPE)
    set(${OUT_REASON} "" PARENT_SCOPE)

    _bridge_find_android_sdk_root(_sdk_root _sdk_reason)
    if (NOT "${_sdk_reason}" STREQUAL "")
        set(${OUT_REASON} "${_sdk_reason}" PARENT_SCOPE)
        return()
    endif()
    if ("${_sdk_root}" STREQUAL "")
        set(${OUT_REASON}
            "Android SDK was not found; set ANDROID_HOME or ANDROID_SDK_ROOT"
            PARENT_SCOPE
        )
        return()
    endif()

    set(_android_jar "${_sdk_root}/platforms/android-${COMPILE_API}/android.jar")
    if(NOT EXISTS "${_android_jar}" OR IS_DIRECTORY "${_android_jar}")
        set(${OUT_REASON}
            "requested Android compile SDK API ${COMPILE_API} is not installed: ${_android_jar}"
            PARENT_SCOPE
        )
        return()
    endif()

    file(GLOB _build_tool_directories LIST_DIRECTORIES TRUE "${_sdk_root}/build-tools/*")
    set(_build_tools_root "")
    set(_build_tools_version "")
    foreach(_candidate IN LISTS _build_tool_directories)
        if (
            NOT EXISTS "${_candidate}/aapt2"
            OR NOT EXISTS "${_candidate}/d8"
            OR NOT EXISTS "${_candidate}/zipalign"
            OR NOT EXISTS "${_candidate}/apksigner"
        )
            continue()
        endif()

        cmake_path(GET _candidate FILENAME _candidate_version)
        if (
            "${_build_tools_root}" STREQUAL ""
            OR _candidate_version VERSION_GREATER _build_tools_version
        )
            set(_build_tools_root "${_candidate}")
            set(_build_tools_version "${_candidate_version}")
        endif()
    endforeach()
    if ("${_build_tools_root}" STREQUAL "")
        set(${OUT_REASON}
            "no complete Android SDK build-tools installation was found under ${_sdk_root}/build-tools; "
            "aapt2, d8, zipalign, and apksigner are required"
            PARENT_SCOPE
        )
        return()
    endif()

    find_program(_javac NAMES javac NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
    find_program(_jar NAMES jar NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
    find_program(_keytool NAMES keytool NO_CACHE NO_CMAKE_FIND_ROOT_PATH)
    find_program(_zip NAMES zip NO_CACHE NO_CMAKE_FIND_ROOT_PATH)

    foreach(_tool IN ITEMS javac jar keytool zip)
        if (NOT _${_tool})
            set(${OUT_REASON} "host ${_tool} executable was not found" PARENT_SCOPE)
            return()
        endif()
    endforeach()

    set(${OUT_AVAILABLE} TRUE PARENT_SCOPE)
    set(${OUT_ANDROID_JAR} "${_android_jar}" PARENT_SCOPE)
    set(${OUT_AAPT2} "${_build_tools_root}/aapt2" PARENT_SCOPE)
    set(${OUT_D8} "${_build_tools_root}/d8" PARENT_SCOPE)
    set(${OUT_ZIPALIGN} "${_build_tools_root}/zipalign" PARENT_SCOPE)
    set(${OUT_APKSIGNER} "${_build_tools_root}/apksigner" PARENT_SCOPE)
    set(${OUT_JAVAC} "${_javac}" PARENT_SCOPE)
    set(${OUT_JAR} "${_jar}" PARENT_SCOPE)
    set(${OUT_KEYTOOL} "${_keytool}" PARENT_SCOPE)
    set(${OUT_ZIP} "${_zip}" PARENT_SCOPE)
    set(${OUT_REASON} "" PARENT_SCOPE)
endfunction()

function(_bridge_android_xml_escape INPUT OUT_VALUE)
    set(_value "${INPUT}")
    string(REPLACE "&" "&amp;" _value "${_value}")
    string(REPLACE "\"" "&quot;" _value "${_value}")
    string(REPLACE "<" "&lt;" _value "${_value}")
    string(REPLACE ">" "&gt;" _value "${_value}")
    set(${OUT_VALUE} "${_value}" PARENT_SCOPE)
endfunction()

# Sets OUT_ATTRIBUTE to the manifest's android:appCategory attribute for CATEGORY, or to nothing when CATEGORY is
# empty. Fails, naming FUNCTION, when CATEGORY is not one of Android's application categories.
function(_bridge_android_application_category_attribute FUNCTION CATEGORY OUT_ATTRIBUTE)
    set(_categories accessibility audio game image maps news productivity social video)
    if("${CATEGORY}" STREQUAL "")
        set(${OUT_ATTRIBUTE} "" PARENT_SCOPE)
        return()
    endif()
    if(NOT CATEGORY IN_LIST _categories)
        list(JOIN _categories ", " _allowed)
        message(
            FATAL_ERROR
            "${FUNCTION}(): APPLICATION_CATEGORY '${CATEGORY}' is not an Android application category; use one of: "
            "${_allowed}"
        )
    endif()
    set(${OUT_ATTRIBUTE} "android:appCategory=\"${CATEGORY}\"" PARENT_SCOPE)
endfunction()

# Encodes the GLES major and minor versions in the two 16-bit fields used by Android's uses-feature declaration.
# A non-GLES application can omit the feature explicitly with GLES_VERSION none.
function(_bridge_android_gles_feature VERSION OUT_FEATURE)
    if(VERSION STREQUAL "none")
        set(${OUT_FEATURE} "" PARENT_SCOPE)
        return()
    endif()
    if(NOT VERSION MATCHES "^([1-9][0-9]*)[.](0|[1-9][0-9]*)$")
        message(FATAL_ERROR "GLES_VERSION must be major.minor or none; got '${VERSION}'")
    endif()
    set(_major "${CMAKE_MATCH_1}")
    set(_minor "${CMAKE_MATCH_2}")
    if(_major GREATER 65535 OR _minor GREATER 65535)
        message(FATAL_ERROR "GLES_VERSION components must fit in 16 bits; got '${VERSION}'")
    endif()
    math(EXPR _hex "(${_major} << 16) | ${_minor}" OUTPUT_FORMAT HEXADECIMAL)
    string(SUBSTRING "${_hex}" 2 -1 _digits)
    string(LENGTH "${_digits}" _length)
    math(EXPR _padding "8 - ${_length}")
    string(REPEAT "0" ${_padding} _zeros)
    set(${OUT_FEATURE} "<uses-feature android:glEsVersion=\"0x${_zeros}${_digits}\" android:required=\"true\" />" PARENT_SCOPE)
endfunction()

function(_bridge_android_require_shared_target TARGET_NAME ROLE OUT_TARGET)
    if(NOT TARGET "${TARGET_NAME}")
        message(FATAL_ERROR "bridge_add_sdl_android_application(): ${ROLE} target '${TARGET_NAME}' does not exist")
    endif()

    get_target_property(_aliased_target "${TARGET_NAME}" ALIASED_TARGET)
    if(_aliased_target)
        set(_target "${_aliased_target}")
    else()
        set(_target "${TARGET_NAME}")
    endif()

    get_target_property(_target_type "${_target}" TYPE)
    if(NOT _target_type STREQUAL "SHARED_LIBRARY")
        message(
            FATAL_ERROR
            "bridge_add_sdl_android_application(): ${ROLE} target '${TARGET_NAME}' must be a shared library; got ${_target_type}"
        )
    endif()

    set(${OUT_TARGET} "${_target}" PARENT_SCOPE)
endfunction()

function(bridge_add_sdl_android_application)
    set(options ALL DEBUGGABLE)
    set(
        one_value_args
        TARGET
        APPLICATION_ID
        APPLICATION_NAME
        MAIN_TARGET
        OUTPUT
        MIN_API
        TARGET_API
        COMPILE_API
        GLES_VERSION
        VERSION_CODE
        VERSION_NAME
        ASSET_DIRECTORY
        ICON_DIRECTORY
        ADAPTIVE_ICON_BACKGROUND_COLOR
        APPLICATION_CATEGORY
    )
    set(multi_value_args RUNTIME_TARGETS)
    cmake_parse_arguments(PARSE_ARGV 0 ARG "${options}" "${one_value_args}" "${multi_value_args}")

    if(ARG_UNPARSED_ARGUMENTS)
        message(
            FATAL_ERROR
            "bridge_add_sdl_android_application(): unknown arguments: ${ARG_UNPARSED_ARGUMENTS}"
        )
    endif()
    if(ARG_KEYWORDS_MISSING_VALUES)
        message(
            FATAL_ERROR
            "bridge_add_sdl_android_application(): missing values for: ${ARG_KEYWORDS_MISSING_VALUES}"
        )
    endif()

    foreach(_required IN ITEMS TARGET APPLICATION_ID APPLICATION_NAME MAIN_TARGET TARGET_API COMPILE_API)
        if(NOT ARG_${_required})
            message(FATAL_ERROR "bridge_add_sdl_android_application(): ${_required} is required")
        endif()
    endforeach()
    if(TARGET "${ARG_TARGET}")
        message(FATAL_ERROR "bridge_add_sdl_android_application(): target '${ARG_TARGET}' already exists")
    endif()
    if(NOT ANDROID)
        message(FATAL_ERROR "bridge_add_sdl_android_application() requires an Android target")
    endif()
    if(NOT DEFINED CMAKE_ANDROID_ARCH_ABI OR "${CMAKE_ANDROID_ARCH_ABI}" STREQUAL "")
        message(FATAL_ERROR "bridge_add_sdl_android_application(): CMAKE_ANDROID_ARCH_ABI is unavailable")
    endif()
    if(NOT ARG_APPLICATION_ID MATCHES "^[A-Za-z][A-Za-z0-9_]*([.][A-Za-z][A-Za-z0-9_]*)+$")
        message(
            FATAL_ERROR
            "bridge_add_sdl_android_application(): APPLICATION_ID '${ARG_APPLICATION_ID}' is not a valid Android application ID"
        )
    endif()

    # The NDK legacy toolchain sets CMAKE_SYSTEM_VERSION to 1 to bypass CMake's own Android handling.
    # ANDROID_PLATFORM_LEVEL is the effective native API after NDK platform adjustments.
    if(NOT "${ANDROID_PLATFORM_LEVEL}" MATCHES "^[1-9][0-9]*$")
        message(FATAL_ERROR
            "bridge_add_sdl_android_application(): ANDROID_PLATFORM_LEVEL must be a positive integer API level; "
            "got '${ANDROID_PLATFORM_LEVEL}'"
        )
    endif()
    if(DEFINED ARG_MIN_API)
        set(_min_api "${ARG_MIN_API}")
    else()
        set(_min_api "${ANDROID_PLATFORM_LEVEL}")
    endif()
    foreach(_level IN ITEMS _min_api ARG_TARGET_API ARG_COMPILE_API)
        if(NOT "${${_level}}" MATCHES "^[1-9][0-9]*$")
            message(FATAL_ERROR
                "bridge_add_sdl_android_application(): ${_level} must be a positive integer API level; got '${${_level}}'"
            )
        endif()
    endforeach()
    set(_target_api "${ARG_TARGET_API}")
    set(_compile_api "${ARG_COMPILE_API}")
    if(_min_api LESS ANDROID_PLATFORM_LEVEL)
        message(FATAL_ERROR
            "bridge_add_sdl_android_application(): MIN_API ${_min_api} is below native API ${ANDROID_PLATFORM_LEVEL}"
        )
    endif()
    if(_target_api LESS _min_api OR _compile_api LESS _target_api)
        message(FATAL_ERROR
            "bridge_add_sdl_android_application(): require MIN_API <= TARGET_API <= COMPILE_API; "
            "got ${_min_api}, ${_target_api}, ${_compile_api}"
        )
    endif()
    if(DEFINED ARG_GLES_VERSION)
        set(_gles_version "${ARG_GLES_VERSION}")
    else()
        set(_gles_version "3.0")
    endif()
    _bridge_android_gles_feature("${_gles_version}" BRIDGE_ANDROID_GLES_FEATURE)

    if(DEFINED ARG_VERSION_CODE)
        set(_version_code "${ARG_VERSION_CODE}")
    else()
        set(_version_code 1)
    endif()
    if(NOT _version_code MATCHES "^[1-9][0-9]*$" OR _version_code GREATER 2100000000)
        message(
            FATAL_ERROR
            "bridge_add_sdl_android_application(): VERSION_CODE must be an integer from 1 through 2100000000"
        )
    endif()
    if(ARG_VERSION_NAME)
        set(_version_name "${ARG_VERSION_NAME}")
    else()
        set(_version_name "1.0")
    endif()

    _bridge_android_require_shared_target("${ARG_MAIN_TARGET}" "MAIN_TARGET" _main_target)
    _bridge_get_sdl(_bridge_sdl_target _sdl_source_dir)
    _bridge_android_require_shared_target("${_bridge_sdl_target}" "SDL" _sdl_target)

    set(_runtime_targets "")
    set(_seen_targets "${_main_target};${_sdl_target}")
    foreach(_runtime_target IN LISTS ARG_RUNTIME_TARGETS)
        _bridge_android_require_shared_target("${_runtime_target}" "RUNTIME_TARGETS" _resolved_runtime_target)
        list(FIND _seen_targets "${_resolved_runtime_target}" _existing_index)
        if(NOT _existing_index EQUAL -1)
            message(
                FATAL_ERROR
                "bridge_add_sdl_android_application(): runtime target '${_runtime_target}' duplicates another packaged target"
            )
        endif()
        list(APPEND _seen_targets "${_resolved_runtime_target}")
        list(APPEND _runtime_targets "${_resolved_runtime_target}")
    endforeach()

    if(NOT _sdl_source_dir)
        message(FATAL_ERROR "bridge_add_sdl_android_application(): bridge_require_sdl() must select vendored SDL")
    endif()
    set(_sdl_java_root "${_sdl_source_dir}/android-project/app/src/main/java")
    if(NOT IS_DIRECTORY "${_sdl_java_root}/org/libsdl/app")
        message(
            FATAL_ERROR
            "bridge_add_sdl_android_application(): SDL Android Java glue was not found under ${_sdl_java_root}"
        )
    endif()
    file(GLOB_RECURSE _sdl_java_sources CONFIGURE_DEPENDS "${_sdl_java_root}/org/libsdl/app/*.java")
    if(NOT _sdl_java_sources)
        message(FATAL_ERROR "bridge_add_sdl_android_application(): SDL Android Java glue is empty")
    endif()

    set(_asset_directory "")
    set(_asset_dependencies "")
    set(_asset_manifest "")
    if(ARG_ASSET_DIRECTORY)
        set(_asset_directory "${ARG_ASSET_DIRECTORY}")
        cmake_path(ABSOLUTE_PATH _asset_directory BASE_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}" NORMALIZE)
        if(NOT IS_DIRECTORY "${_asset_directory}")
            message(
                FATAL_ERROR
                "bridge_add_sdl_android_application(): ASSET_DIRECTORY is not a directory: ${_asset_directory}"
            )
        endif()
        file(
            GLOB_RECURSE _asset_relative_paths
            CONFIGURE_DEPENDS
            LIST_DIRECTORIES FALSE
            RELATIVE "${_asset_directory}"
            "${_asset_directory}/*"
        )
        foreach(_asset_relative_path IN LISTS _asset_relative_paths)
            list(APPEND _asset_dependencies "${_asset_directory}/${_asset_relative_path}")
        endforeach()
    endif()

    set(_icon_dependencies "")
    set(_icon_directory "")
    set(_icon_python "")
    set(_icon_script "")
    set(_resource_flats "")
    set(_resource_sources "")
    set(_resource_ready "")
    set(BRIDGE_ANDROID_ICON_ATTRIBUTE "")
    if(ARG_ICON_DIRECTORY)
        if(NOT ARG_ADAPTIVE_ICON_BACKGROUND_COLOR)
            message(
                FATAL_ERROR
                "bridge_add_sdl_android_application(): ADAPTIVE_ICON_BACKGROUND_COLOR is required with ICON_DIRECTORY"
            )
        endif()
        if(NOT ARG_ADAPTIVE_ICON_BACKGROUND_COLOR MATCHES "^#[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f]$")
            message(
                FATAL_ERROR
                "bridge_add_sdl_android_application(): ADAPTIVE_ICON_BACKGROUND_COLOR must be #RRGGBB"
            )
        endif()
        # Legacy launcher icons use opaque/; adaptive foreground and themed layers use adaptive/ and monochrome/.
        _bridge_validate_icon_directory("${ARG_ICON_DIRECTORY}" _icon_directory _icon_python _icon_dependencies)
        set(BRIDGE_ANDROID_ICON_ATTRIBUTE "android:icon=\"@mipmap/ic_launcher\"")
        set(_icon_script "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../scripts/bridge_icons.py")
        foreach(_density IN ITEMS mdpi hdpi xhdpi xxhdpi xxxhdpi)
            foreach(_name IN ITEMS ic_launcher ic_launcher_foreground ic_launcher_monochrome)
                list(APPEND _resource_sources
                    "${CMAKE_CURRENT_BINARY_DIR}/${ARG_TARGET}-package/res/mipmap-${_density}/${_name}.png"
                )
                list(APPEND _resource_flats
                    "${CMAKE_CURRENT_BINARY_DIR}/${ARG_TARGET}-package/compiled/mipmap-${_density}_${_name}.png.flat"
                )
            endforeach()
        endforeach()
        list(APPEND _resource_sources
            "${CMAKE_CURRENT_BINARY_DIR}/${ARG_TARGET}-package/res/values/colors.xml"
            "${CMAKE_CURRENT_BINARY_DIR}/${ARG_TARGET}-package/res/mipmap-anydpi-v26/ic_launcher.xml"
        )
        list(APPEND _resource_flats
            "${CMAKE_CURRENT_BINARY_DIR}/${ARG_TARGET}-package/compiled/values_colors.arsc.flat"
            "${CMAKE_CURRENT_BINARY_DIR}/${ARG_TARGET}-package/compiled/mipmap-anydpi-v26_ic_launcher.xml.flat"
        )
    elseif(ARG_ADAPTIVE_ICON_BACKGROUND_COLOR)
        message(
            FATAL_ERROR
            "bridge_add_sdl_android_application(): ADAPTIVE_ICON_BACKGROUND_COLOR requires ICON_DIRECTORY"
        )
    endif()

    _bridge_find_android_packaging_environment(
        "${_compile_api}"
        _packaging_available
        _android_jar
        _aapt2
        _d8
        _zipalign
        _apksigner
        _javac
        _jar
        _keytool
        _zip
        _packaging_reason
    )
    if(NOT _packaging_available)
        message(FATAL_ERROR "Bridge Android packaging is unavailable: ${_packaging_reason}")
    endif()
    if(ARG_OUTPUT)
        set(_output "${ARG_OUTPUT}")
    else()
        set(_output "${ARG_TARGET}.apk")
    endif()
    cmake_path(ABSOLUTE_PATH _output BASE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}" NORMALIZE)
    set(_package_dir "${CMAKE_CURRENT_BINARY_DIR}/${ARG_TARGET}-package")
    set(_manifest "${_package_dir}/AndroidManifest.xml")
    set(_dex "${_package_dir}/dex/classes.dex")
    set(_keystore "${_package_dir}/debug.keystore")
    set(_package_script "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../scripts/bridge_android_package.cmake")
    set(_package_inputs "${_package_dir}/inputs-$<CONFIG>.cmake")
    set(_library_sources "$<TARGET_FILE:${_main_target}>;$<TARGET_FILE:${_sdl_target}>")
    set(_library_names "libmain.so;libSDL3.so")
    foreach(_runtime_target IN LISTS _runtime_targets)
        list(APPEND _library_sources "$<TARGET_FILE:${_runtime_target}>")
        list(APPEND _library_names "$<TARGET_FILE_NAME:${_runtime_target}>")
    endforeach()

    _bridge_android_application_category_attribute(
        bridge_add_sdl_android_application "${ARG_APPLICATION_CATEGORY}" BRIDGE_ANDROID_APPLICATION_CATEGORY_ATTRIBUTE
    )
    _bridge_android_xml_escape("${ARG_APPLICATION_NAME}" BRIDGE_ANDROID_APPLICATION_NAME)
    _bridge_android_xml_escape("${_version_name}" BRIDGE_ANDROID_VERSION_NAME)
    set(BRIDGE_ANDROID_APPLICATION_ID "${ARG_APPLICATION_ID}")
    set(BRIDGE_ANDROID_VERSION_CODE "${_version_code}")
    set(BRIDGE_ANDROID_MIN_API "${_min_api}")
    set(BRIDGE_ANDROID_TARGET_API "${_target_api}")
    # Debug access is independent of build type: optimized GPU tests need run-as, but shipping APKs must not enable it.
    if(ARG_DEBUGGABLE)
        set(BRIDGE_ANDROID_DEBUGGABLE "true")
    else()
        set(BRIDGE_ANDROID_DEBUGGABLE "false")
    endif()
    file(MAKE_DIRECTORY "${_package_dir}")
    configure_file(
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/BridgeAndroidManifest.xml.in"
        "${_manifest}"
        @ONLY
    )

    if(_asset_directory)
        string(JOIN "\n" _asset_manifest_content ${_asset_relative_paths})
        string(APPEND _asset_manifest_content "\n")
        set(_asset_manifest "${_package_dir}/assets.list")
        file(GENERATE OUTPUT "${_asset_manifest}" CONTENT "${_asset_manifest_content}")
    endif()

    configure_file(
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/BridgeAndroidPackageInputs.cmake.in"
        "${_package_dir}/inputs.cmake.in"
        @ONLY
    )
    file(GENERATE OUTPUT "${_package_inputs}" INPUT "${_package_dir}/inputs.cmake.in")

    add_custom_command(
        OUTPUT "${_dex}"
        COMMAND "${CMAKE_COMMAND}" "-DINPUTS=${_package_inputs}" -DOPERATION=dex -P "${_package_script}"
        DEPENDS "${_package_inputs}" "${_package_script}" "${_android_jar}" "${_javac}" "${_jar}" "${_d8}"
            ${_sdl_java_sources}
        VERBATIM
    )
    if(_resource_flats)
        set(_resource_ready "${_package_dir}/resources.ready")
        add_custom_command(
            OUTPUT "${_resource_ready}" ${_resource_flats} ${_resource_sources}
            COMMAND "${CMAKE_COMMAND}" "-DINPUTS=${_package_inputs}" -DOPERATION=resources -P "${_package_script}"
            DEPENDS "${_package_inputs}" "${_package_script}" "${_aapt2}" "${_icon_python}" "${_icon_script}"
                ${_icon_dependencies}
            VERBATIM
        )
    endif()

    add_custom_command(
        OUTPUT "${_keystore}"
        COMMAND
            "${_keytool}"
            -genkeypair
            -keystore "${_keystore}"
            -storetype JKS
            -storepass android
            -keypass android
            -alias androiddebugkey
            -keyalg RSA
            -keysize 2048
            -validity 10000
            -dname "CN=Android Debug,O=Android,C=US"
            -noprompt
        VERBATIM
    )

    add_custom_command(
        OUTPUT "${_output}"
        COMMAND "${CMAKE_COMMAND}" "-DINPUTS=${_package_inputs}" -DOPERATION=apk -P "${_package_script}"
        DEPENDS
            "${_keystore}"
            "${_manifest}"
            "${_android_jar}"
            "${_package_inputs}"
            "${_package_script}"
            "${_dex}"
            "${_aapt2}"
            "${_zip}"
            "${_zipalign}"
            "${_apksigner}"
            ${_resource_flats}
            ${_resource_ready}
            ${_asset_manifest}
            ${_asset_dependencies}
            "${_main_target}"
            "${_sdl_target}"
            ${_runtime_targets}
        VERBATIM
    )

    if(ARG_ALL)
        add_custom_target("${ARG_TARGET}" ALL DEPENDS "${_output}")
    else()
        add_custom_target("${ARG_TARGET}" DEPENDS "${_output}")
    endif()
    set_property(TARGET "${ARG_TARGET}" PROPERTY BRIDGE_ANDROID_PACKAGE_INPUTS "${_package_inputs}")
    set_property(TARGET "${ARG_TARGET}" PROPERTY BRIDGE_ANDROID_PRODUCER_DEPENDENCIES
        "${_dex};${_manifest};${_resource_ready};${_resource_flats};${_resource_sources};${_asset_manifest};${_asset_dependencies};${_main_target};${_sdl_target};${_runtime_targets}")
    set_property(TARGET "${ARG_TARGET}" PROPERTY BRIDGE_ANDROID_APK "${_output}")
    set_property(TARGET "${ARG_TARGET}" PROPERTY BRIDGE_ANDROID_APPLICATION_ID "${ARG_APPLICATION_ID}")
    set_property(TARGET "${ARG_TARGET}" PROPERTY BRIDGE_ANDROID_ACTIVITY "org.libsdl.app.SDLActivity")
endfunction()

# Export one non-debuggable RelWithDebInfo application's native and common bundle inputs. This is deliberately
# opt-in and always validates the current inputs; it does not depend on the APK or either signing identity.
function(bridge_add_android_native_producer)
    cmake_parse_arguments(PARSE_ARGV 0 ARG "" "TARGET;APPLICATION_TARGET;OUTPUT" "")
    if(ARG_UNPARSED_ARGUMENTS OR ARG_KEYWORDS_MISSING_VALUES OR NOT ARG_TARGET OR NOT ARG_APPLICATION_TARGET
        OR NOT ARG_OUTPUT)
        message(FATAL_ERROR "bridge_add_android_native_producer(): TARGET, APPLICATION_TARGET and OUTPUT are required")
    endif()
    if(NOT ANDROID OR NOT CMAKE_BUILD_TYPE STREQUAL "RelWithDebInfo" OR CMAKE_CONFIGURATION_TYPES)
        message(FATAL_ERROR "Android native producers require a single-config RelWithDebInfo Android build")
    endif()
    if(NOT TARGET "${ARG_APPLICATION_TARGET}")
        message(FATAL_ERROR "Unknown Android application target: ${ARG_APPLICATION_TARGET}")
    endif()
    get_target_property(_inputs "${ARG_APPLICATION_TARGET}" BRIDGE_ANDROID_PACKAGE_INPUTS)
    get_target_property(_dependencies "${ARG_APPLICATION_TARGET}" BRIDGE_ANDROID_PRODUCER_DEPENDENCIES)
    if(NOT _inputs OR NOT _dependencies)
        message(FATAL_ERROR "Target is not a Bridge Android application: ${ARG_APPLICATION_TARGET}")
    endif()
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    if(NOT CMAKE_OBJCOPY OR NOT EXISTS "${CMAKE_OBJCOPY}")
        message(FATAL_ERROR "Android native producer requires the toolchain's CMAKE_OBJCOPY")
    endif()
    set(_system_libraries "${CMAKE_ANDROID_NDK}/meta/system_libs.json")
    if(NOT EXISTS "${_system_libraries}")
        message(FATAL_ERROR "Android native producer requires NDK system library metadata: ${_system_libraries}")
    endif()
    set(_output "${ARG_OUTPUT}")
    cmake_path(ABSOLUTE_PATH _output BASE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}" NORMALIZE)
    set(_package_script "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../scripts/bridge_android_package.cmake")
    set(_native_script "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../scripts/bridge_android_native.py")
    cmake_path(IS_PREFIX CMAKE_BINARY_DIR "${_output}" NORMALIZE _inside_build)
    if(NOT _inside_build OR _output STREQUAL CMAKE_BINARY_DIR)
        message(FATAL_ERROR "Android native producer output must be inside the build tree: ${_output}")
    endif()
    # Export selected host paths separately from the portable ZIP. The package input description is generated
    # per configuration and contains the exact compile SDK and SDK tool selection for this application.
    add_custom_target("${ARG_TARGET}"
        COMMAND "${CMAKE_COMMAND}" "-DINPUTS=${_inputs}" -DOPERATION=native-producer
            "-DOUTPUT=${_output}" "-DPYTHON=${Python3_EXECUTABLE}" "-DOBJCOPY=${CMAKE_OBJCOPY}"
            "-DSYSTEM_LIBRARIES=${_system_libraries}" "-DCOMPILER=${CMAKE_CXX_COMPILER}"
            "-DBUILD_TOOL=${CMAKE_MAKE_PROGRAM}"
            -P "${_package_script}"
        DEPENDS ${_dependencies} "${_inputs}" "${_package_script}" "${_native_script}" "${CMAKE_OBJCOPY}" "${_system_libraries}"
        BYPRODUCTS "${_output}" "${_output}.tools.json"
        VERBATIM
    )
    set_property(TARGET "${ARG_TARGET}" PROPERTY BRIDGE_ANDROID_NATIVE_INPUTS "${_output}")
endfunction()
