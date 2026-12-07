# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

cmake_minimum_required(VERSION 3.31.6)
project(AndroidSdkPolicy LANGUAGES NONE)

# Configure the real packaging API with controlled native and SDK inputs. No Android tools are executed.
set(ANDROID TRUE)
set(CMAKE_ANDROID_ARCH_ABI arm64-v8a)
set(CMAKE_SYSTEM_VERSION 1)
set(ANDROID_PLATFORM_LEVEL "${NATIVE_API}")
include("${BRIDGE_SOURCE_DIR}/cmake/BridgeApplication.cmake")
add_library(main SHARED IMPORTED)
set_target_properties(main PROPERTIES IMPORTED_LOCATION "${CMAKE_CURRENT_BINARY_DIR}/libmain.so")
add_library(SDL3::SDL3 SHARED IMPORTED)
set_target_properties(SDL3::SDL3 PROPERTIES IMPORTED_LOCATION "${CMAKE_CURRENT_BINARY_DIR}/libSDL3.so")
set_property(GLOBAL PROPERTY _BRIDGE_SDL_VERSION 3.4.18)
set_property(GLOBAL PROPERTY _BRIDGE_SDL_SOURCE_DIR "${FIXTURE_SDL}")

set(_args TARGET game APPLICATION_ID com.example.game APPLICATION_NAME Game MAIN_TARGET main APPLICATION_CATEGORY game)
foreach(_arg IN ITEMS MIN_API TARGET_API COMPILE_API GLES_VERSION VERSION_CODE)
    if(DEFINED ${_arg})
        list(APPEND _args ${_arg} "${${_arg}}")
    endif()
endforeach()
if(WRAPPER)
    bridge_add_sdl_application(${_args} RUN_TARGET game_run LAUNCHER_SOURCES unused.c)
else()
    bridge_add_sdl_android_application(${_args})
endif()
