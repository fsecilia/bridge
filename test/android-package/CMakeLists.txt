# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

cmake_minimum_required(VERSION 3.31.6)
project(AndroidPackagingFixture LANGUAGES NONE)

# Host-only graph test with imported, non-ELF payload fixtures and controlled Android tool doubles.
set(ANDROID TRUE)
if(NOT DEFINED CMAKE_ANDROID_ARCH_ABI)
    set(CMAKE_ANDROID_ARCH_ABI arm64-v8a)
endif()
set(CMAKE_SYSTEM_VERSION 1)
set(ANDROID_PLATFORM_LEVEL 24)
include("${BRIDGE_SOURCE_DIR}/cmake/BridgeApplication.cmake")
foreach(_name IN ITEMS main SDL3::SDL3 extra)
    add_library("${_name}" SHARED IMPORTED)
endforeach()
set_target_properties(main PROPERTIES IMPORTED_LOCATION "${FIXTURE}/native/libgame.so")
set_target_properties(SDL3::SDL3 PROPERTIES IMPORTED_LOCATION "${FIXTURE}/native/libSDL3.so")
set_target_properties(extra PROPERTIES IMPORTED_LOCATION "${FIXTURE}/native/${EXTRA_NAME}")
set_property(GLOBAL PROPERTY _BRIDGE_SDL_VERSION 3.4.18)
set_property(GLOBAL PROPERTY _BRIDGE_SDL_SOURCE_DIR "${FIXTURE}/sdl")
set(_icons)
if(WITH_ICONS)
    list(APPEND _icons ICON_DIRECTORY "${FIXTURE}/icons" ADAPTIVE_ICON_BACKGROUND_COLOR "#102030")
endif()
bridge_add_sdl_android_application(
    TARGET game APPLICATION_ID com.example.game APPLICATION_NAME Game MAIN_TARGET main RUNTIME_TARGETS extra
    TARGET_API 35 COMPILE_API 36 VERSION_CODE 7 ASSET_DIRECTORY "${FIXTURE}/assets" ${_icons}
)

if(WITH_NATIVE_PRODUCER)
    bridge_add_android_native_producer(TARGET game_native APPLICATION_TARGET game OUTPUT "${CMAKE_BINARY_DIR}/native.zip")
endif()
