# Bridge

Bridge provides CMake-side build, execution, installation, and packaging helpers for applications targeting several operating systems. Linux is the current primary development host; Windows cross-compilation and packaging also support macOS hosts.

## Applications on every platform

`BridgeApplication.cmake` turns a shared library with an SDL entry point into a runnable application on Linux, Windows, and Android with one call. It chooses the platform-specific functions described in the sections below, so the consumer does not branch on the platform.

```cmake
include(external/bridge/cmake/BridgeSDL.cmake)
include(external/bridge/cmake/BridgeApplication.cmake)
bridge_require_sdl(VERSION "3.2.0...<4.0" EXTERNAL_NAME sdl)

add_library(game_main SHARED main.cpp)
target_link_libraries(game_main PRIVATE SDL3::SDL3)

bridge_add_sdl_application(
    ALL
    TARGET game
    RUN_TARGET game_run
    MAIN_TARGET game_main
    LAUNCHER_SOURCES launcher.cpp
    APPLICATION_ID com.example.game
    APPLICATION_NAME "Example Game"
    ASSET_DIRECTORY "${CMAKE_SOURCE_DIR}/assets/runtime"
    ICON_DIRECTORY "${CMAKE_SOURCE_DIR}/assets/icons"
    ADAPTIVE_ICON_BACKGROUND_COLOR "#070508"
    DESKTOP_CATEGORIES Game
)
```

On Android, `game` is the APK packaging target and `game_run` installs and launches it. `ALL`, `OUTPUT`, `VERSION_NAME`, `VERSION_CODE`, `MIN_API`, and `APPLICATION_CATEGORY` apply only to the APK.

Elsewhere, `game` is an executable built from `LAUNCHER_SOURCES`, a `main()` that forwards to the library, linked with `MAIN_TARGET` and `SDL3::SDL3`. It receives Canon's build policy, so Canon must be loaded first. `game_run` runs it under Bridge's Wine runner on Windows and directly on the host otherwise. `MAIN_TARGET` must be a shared library on every platform, because Android loads it as `libmain.so`.

`ICON_DIRECTORY` adds the Android launcher icons, the embedded Windows icon, or the Linux desktop entry. Its companion arguments are validated on every platform, so a project that configures on Linux does not fail later on Android.

### Running desktop executables from the build tree

```cmake
bridge_stage_runtime(
    TARGET game
    ASSET_DIRECTORY "${CMAKE_SOURCE_DIR}/assets/runtime"
    ICON_DIRECTORY "${CMAKE_SOURCE_DIR}/assets/icons"
)
```

`bridge_stage_runtime()` makes an executable runnable from the build tree. On Windows it stages DLLs as `bridge_stage_win32_runtime()` does. It stages the asset directory's contents beside the executable and the icon directory as `icons/` beside it, the same layout `bridge_install_linux_desktop_application()` installs. Unchanged files are not rewritten, and a file removed from a source directory is removed from the staged copy on the next build. Other files beside the executable, including the executable itself, are never touched. `bridge_add_sdl_application()` calls it for desktop executables, and other tools can call it directly; with no directories it stages only what the platform needs, which on Linux is nothing.

Executables that share an output directory share one staging target, named `<first executable>_runtime_assets`, so the build never copies into one directory concurrently. Every executable in the directory depends on it, and it stages everything any of them requested, so a tool that asks only for assets still finds the icons another program staged. Each place in the directory (the directory itself, and `icons/`) is filled from one source directory; asking for a different source for the same place is a configuration error.

### Run targets

`bridge_add_run_target(TARGET game_run APPLICATION_TARGET game)` adds a target that builds an application and starts it: an APK through Bridge's Android application runner, a Windows executable through its Wine runner, or a host executable directly. Cross-compiling for any other system is an error.

## Windows cross-compilation

Bridge's Windows profile cross-compiles with LLVM-MinGW on Linux or macOS. Wine is optional and is needed only for executing Windows programs and tests. If no Wine backend is configured, requesting execution fails with a clear error; compilation, installation, and packaging remain available. A configured Windows CTest executable stays registered and reports the missing backend when run. When present, Wine is invoked through a POSIX runner. A small POSIX `sh` runner keeps Wine's background processes detached from captured test output so CTest does not wait for Wine's idle shutdown after each executable. The toolchain first honors `BRIDGE_LLVM_MINGW_ROOT`, then the environment variable of the same name, then searches a target-prefixed LLVM-MinGW compiler already on `PATH` and `/opt/llvm-mingw`. Bridge also adds LLVM-MinGW's target runtime DLL directory to Wine's executable search path.

### Isolated Wine validation sessions

For tests of installed Windows distributions, Bridge provides `runner/bridge-wine-validation.sh`. It wraps one test command, which can perform multiple installation, execution, reinstallation, and uninstallation steps against the same fresh Wine prefix. Unlike the regular build-tree runner, it requires a working Wayland socket, configures `HKCU\Software\Wine\Drivers` with `Graphics=wayland`, verifies that setting, and unsets `DISPLAY`. It never uses the developer's default Wine prefix.

Pass an absolute validation directory and a command that performs the application-specific tests:

```sh
runner/bridge-wine-validation.sh --output "$PWD/build/validation/wine" -- /path/to/package-tests
```

Each session creates a unique prefix under `prefixes/` and keeps its output under `logs/` and `results/`. It stops that prefix's Wine server before cleanup. A successful run removes the prefix unless `--keep-prefix` is given; a failure preserves the prefix for investigation and returns a nonzero status. Logs and results are retained in both cases. Stopped, old prefixes can be removed by deleting the `prefixes/` directory without deleting logs or test results. This runner provides the session lifecycle only; the consumer owns package assertions and chooses when to invoke them.

On Wayland hosts, the Wine runner checks `WAYLAND_DISPLAY` and its Unix socket. When the socket exists, Bridge unsets `DISPLAY` for all Wine child processes, including startup, so Wine can use its native Wayland driver. On X11-only hosts, `DISPLAY` is preserved. If Wayland is advertised but its socket is unavailable, Bridge reports the problem and keeps X11 when available. Once Wayland is selected, a Wine failure is reported without silently retrying X11. Bridge does not modify the Wine registry or the calling shell's environment.

A project using Bridge can include `external/bridge/cmake/BridgePresets.json` from its `CMakePresets.json`. Bridge's preset file includes Canon's presets and adds `win32-debug`, `win32-release`, `win32-asan`, `win32-tidy`, and `win32-coverage` with matching build, test, and workflow presets. Preset composition reads Canon from `external/canon` in the consuming source tree, so Bridge and the consumer use the same Canon preset policy.

A consumer preset that inherits a Bridge platform preset from the consumer's own `CMakePresets.json` must set `toolchainFile` itself, for example `"${sourceDir}/external/bridge/toolchains/bridge-win32.cmake"`. Bridge writes its toolchain paths as `${fileDir}/../toolchains/...`, and CMake expands an inherited `${fileDir}` against the file of the preset being configured rather than the file that wrote it, so the inherited path resolves one directory above the consumer's source root.

Bridge also exposes a consumer-facing Win32 run target, parallel to its Android application run target. The run target depends on the consumer's executable, invokes the same Wine runner used by Bridge tests, and preserves Wine's display selection and LLVM-MinGW runtime configuration. Cross-compilation still works without Wine installed; invoking the run target then fails explicitly.

```cmake
include(external/bridge/cmake/BridgeWin32Run.cmake)
bridge_add_win32_run_target(
    TARGET game_run
    APPLICATION_TARGET game_exe
)
```

Build and run with one command:

```sh
cmake --build --preset win32-debug --target game_run
```

The target is intended for IDE and developer workflows, not for CTest. CMake Tools does not treat CMake custom build targets as debugger launch targets; IDEs can invoke the build target through their task integration.

Windows executables also need their DLL dependencies in the build tree. Bridge provides a separate staging API that copies CMake-managed runtime DLLs and, for recognized llvm-mingw C++ compilers, `libc++.dll` and `libunwind.dll` next to the executable after it links:

```cmake
include(external/bridge/cmake/BridgeWin32Runtime.cmake)
bridge_stage_win32_runtime(TARGET game_exe)
```

Call this from the CMake directory that defines `game_exe`, after creating the executable. The helper requires a Windows target and does not require Wine. For llvm-mingw it fails configuration if a required compiler DLL is missing. It covers build-tree execution, not a release package or arbitrary DLLs loaded at runtime outside the CMake dependency graph.

If LLVM-MinGW is installed in a nonstandard location, set the root explicitly when configuring:

```bash
cmake --preset win32-debug -DBRIDGE_LLVM_MINGW_ROOT=/path/to/llvm-mingw
```

Machine-local paths do not need to be committed or added globally to `PATH`.

### Windows build prerequisites on Linux

Windows cross-compilation needs CMake, Ninja, Python, and LLVM-MinGW. ZIP packaging needs no additional host tool. NSIS installers additionally need `makensis`; Wine is optional and is used only to execute Windows applications and tests. SDL and other Windows-target application dependencies are resolved separately by the consuming project through Canon. Bridge checks for the toolchain when configuring and reports missing requirements for requested build and execution operations.

#### Windows build prerequisites on Arch and Arch-based distributions

Install the host tools from the configured pacman repositories, updating the system as part of the operation to avoid a partial upgrade:

```sh
sudo pacman -Syu --needed cmake ninja python
```

On stock Arch, `llvm-mingw` and `nsis` are available from the AUR rather than the official repositories. Install LLVM-MinGW using your preferred AUR workflow; for example, with `paru`:

```sh
paru -S llvm-mingw
```

Arch derivatives may provide either package through their configured repositories instead. No particular AUR helper is required by Bridge.

For **optional NSIS installer packaging**, install `nsis` using your distribution's packages or the AUR. As of November 7, 2026, building AUR `nsis` 3.13-2 on an Arch-based system with LLVM-MinGW 23.1.0 exposed a package-provider conflict: `llvm-mingw` satisfied pacman's GNU MinGW dependency names without supplying the GNU assembler expected by the `mingw-w64-zlib` build. Its `i686-w64-mingw32-gcc` invocation then used the native Linux assembler and failed on Windows COFF directives such as `.def` and `.scl`.

Until the packaging dependencies are corrected, the verified workaround is to install the complete GNU MinGW toolchain components explicitly before building NSIS from the AUR:

```sh
sudo pacman -S --needed \
    mingw-w64-gcc \
    mingw-w64-binutils \
    mingw-w64-headers \
    mingw-w64-crt \
    mingw-w64-winpthreads

command -v i686-w64-mingw32-as
paru -S nsis
makensis -VERSION
```

These GNU MinGW packages are required here to **build the AUR NSIS package**, not to cross-compile Tinderbox, which continues to use LLVM-MinGW. This workaround reflects the observed package state on that date; check whether the AUR or distribution packages have since fixed the dependency chain before installing a second compiler toolchain. An official, prebuilt `makensis` does not require rebuilding NSIS or its Windows stub dependencies.

Once `makensis` is available, the intermediate compiler can be uninstalled:
```sh
pacman -Rs --print mingw-w64-gcc
sudo pacman -Rns mingw-w64-gcc
```

For optional Windows execution and tests under Wine, install it separately:

```sh
sudo pacman -S --needed wine
```

Check the Windows compiler with `x86_64-w64-mingw32-clang++ --version`. For NSIS packaging, check `makensis -VERSION`. These checks do not verify that application-specific Windows libraries have been built; those still need to be available to the consuming project. On other Linux distributions, install the equivalent tools using the distribution's package manager before configuring Bridge.

### Windows installation components

Install a Windows executable, all DLLs discovered by CMake, explicitly listed shared runtime targets, compiler runtime DLLs, and asset directories through a single Bridge helper:

```cmake
include(external/bridge/cmake/BridgeWin32Install.cmake)
bridge_install_win32_application(
    TARGET game_exe
    COMPONENT standalone
    RUNTIME_TARGETS game_main SDL3::SDL3
    ASSET_DIRECTORY "${CMAKE_BINARY_DIR}/game-runtime"
    ICON_DIRECTORY "${CMAKE_SOURCE_DIR}/assets/icons"
)
```

The installed layout places the `.exe`, DLLs, and asset directory contents at the package root, with the icon tree under `icons/`. This keeps SDL title storage and window-icon loading consistent with build-tree execution. An explicit `RUNTIME_TARGETS` entry is important for libraries loaded dynamically, which CMake cannot discover from link dependencies alone. The helper accepts imported shared targets, including installed SDL packages. It uses the same LLVM-MinGW compiler DLL resolver as build-tree staging, and it does not require Wine or NSIS.

Install one component for a staging directory, or let CPack execute the install step while creating a ZIP:

```sh
cmake --install build/win32-release --config Release --component standalone --prefix build/stage/windows
cpack --config build/win32-release/CPackConfig.cmake -G ZIP -C Release -B build/dist
```

The consuming project owns component names, package identity, CPack options, and installer branding. CPack runs installation rules internally; do not stage the component separately before running CPack. Native Windows execution, image resources, and DLL loading still require target-platform validation before shipping.

### Distribution targets and collection

Bridge supports a per-build-tree distribution target and a host-side collector through `cmake/BridgeDistribution.cmake`. The consuming project owns its CPack package names, selected distribution formats, and install components. Each selected packaging target must produce a specific file in the build tree's `dist/` directory.

Register the per-tree target after the packaging targets:

```cmake
include(external/bridge/cmake/BridgeDistribution.cmake)
bridge_add_distribution_target(
    TARGET game_distribution
    OUTPUT_DIRECTORY "${PROJECT_BINARY_DIR}/dist"
    PLATFORM windows-x64
    VERSION "${PROJECT_VERSION}"
    RELEASE_REVISION 1
    ARTIFACTS "windows-zip|game.zip" "windows-installer|game.exe"
    DEPENDS game_zip game_installer
)
```

The target verifies each named artifact and writes `dist/manifest.json` with its type, platform, version, positive integer release revision, relative path, SHA-256 checksum, and `validation: not_run`. `not_run` means that neither Wine nor native runtime tests have been executed as part of this packaging operation. Nothing searches the output directory for files left by previous releases.

A separately configured host-native build tree may then coordinate one or more **other** build trees:

```cmake
bridge_add_distribution_collection(
    TARGET game_distribution
    OUTPUT_DIRECTORY "${PROJECT_SOURCE_DIR}/build/dist"
    EXPECTED_SOURCE "${PROJECT_SOURCE_DIR}"
    VERSION "${PROJECT_VERSION}"
    RELEASE_REVISION 1
    BUILD_TREES "${PROJECT_SOURCE_DIR}/build/win32-release|game_distribution"
)
```

To validate collected packages before publishing their manifest, provide an executable `VALIDATOR` and optional `VALIDATION_ARGS` to `bridge_add_distribution_collection()`. Bridge invokes the executable with `--manifest <candidate.json> --report <report.json>` followed by those arguments. The candidate is the collected schema-version-1 manifest with checksums. The validator must write a schema-version-1 report containing an `artifacts` object keyed by each collected relative path, such as `windows-x64/game.zip`. Each entry is an object of named checks whose values are `passed` or `not_run`; any requested failed check must cause the validator to exit unsuccessfully. The collector checks every result, rejects missing or extra entries and invalid states, and publishes schema-version-2 `build/dist/manifest.json` with the result objects. A failing validator prevents the top-level manifest from being published. Without a validator, the collected manifest retains schema version 1 and `validation: not_run`.

A producer can instead be a workflow preset, listed in `WORKFLOW_BUILD_TREES` with entries formatted as `<build-dir>|<workflow-preset>[|<launcher>]`. Bridge runs `cmake --workflow --preset <workflow-preset>` once from the expected source directory: with the coordinator's own CMake, or as `<launcher> cmake ...` inside the launched environment. The workflow's final step must build the producer's distribution target. Bridge removes `<build-dir>/dist/manifest.json` before the workflow starts, so a manifest from an earlier run cannot stand in for one the workflow did not write. Unlike an ordinary `BUILD_TREES` entry, the workflow producer may start without a configured build tree, and the workflow's own presets decide its cache settings on every run. Bridge checks the configured source identity after the workflow. For Steam Linux, the launcher is `runner/bridge-steamrt4.sh`; it reads the consumer's committed `steamrt4-sdk.image` unless `BRIDGE_STEAMRT4_SDK_IMAGE` overrides it. A failed configure, build, test, packaging step, or manifest check stops collection and leaves no published manifest. Different producer kinds can be combined under one collection target. The collection target runs in the terminal pool, so producer output streams while it builds.

The collector calls `cmake --build` for each listed tree and copies only the manifest entries after verifying their checksums. Every producer must match the coordinator's expected `VERSION` and `RELEASE_REVISION`; older manifests without the release revision must be regenerated. It records platform-specific paths such as `windows-x64/game.zip` in `build/dist/manifest.json`. Each build tree must already be configured; the collector checks the configured source directory (not a Git revision) and refuses to invoke itself recursively. If a requested tree is not configured, a required target fails, or any artifact is missing or corrupt, the collection fails instead of silently skipping it. Bridge does not configure other toolchains, install their prerequisites, or depend on Wine to coordinate distributions.

The coordinator is a build target, not an `ALL` dependency; ordinary application builds require none of the optional distribution environments. Each distribution still requires release validation on its native target platform before shipping.

### Release coordination

Reuse configured producer trees and let CMake and the native build tool handle incremental builds. Do not edit release inputs or run another build against a selected producer tree during distribution. If you suspect stale build outputs, explicitly clean and rebuild the affected tree. Distribution validates the resulting artifacts; it does not independently reconstruct the build dependency graph. Keep staging and final outputs separate, and archive successful releases explicitly if they need to survive future builds or cleaning.

## Steam Linux Runtime 4 SDK

Bridge supplies Steam SDK GCC presets that are offered only inside the SDK container, a configure-time SDK identity check, a rootless, network-isolated Podman launcher that reads the consumer's committed image pin, and a script that runs a packaged artifact under an installed Steam Linux Runtime 4, optionally under gdbserver. See [Steam Linux builds](steam_linux.md) for Arch installation, the disposable SDK shell, optional persistent Distrobox setup, dependency handling, SDK validation, and running packages.

## Android prototype

Bridge's Android profiles use the NDK's supported CMake toolchain file and deploy headless executables through `adb`. The Android toolchain is intentionally limited to target establishment: NDK, ABI, minimum API, and the NDK toolchain itself. Set `CMAKE_ANDROID_NDK` or `ANDROID_NDK_ROOT` to select the NDK; Bridge does not search installed NDK versions.

SDK and runtime discovery happen separately after the Android target has been established. Bridge uses `ANDROID_HOME` (or `ANDROID_SDK_ROOT`) to locate the SDK and prefers `<sdk>/platform-tools/adb` over a same-named host executable. Host-program fallback searches do not use Android target roots. Without an SDK setting, headless tests can use `adb` on `PATH`, but APK packaging requires an SDK.

Bridge provides `android-x86_64-*` and `android-arm64-*` profiles for every Canon intent. The default Android platform is API 24 and can be overridden with `BRIDGE_ANDROID_PLATFORM`.

The Android runner selects exactly one online device that supports the target ABI. If multiple compatible devices are connected, set `BRIDGE_ANDROID_SERIAL` to the desired adb serial. The runner pushes each headless executable to `/data/local/tmp`, marks it executable, and runs it through `adb shell` while preserving target arguments, stdout, stderr, and exit status.

This first headless runner does not claim to mirror the host process environment or host working-directory contents onto Android. Tests that need environment variables or runtime files need an explicit deployment contract rather than an implicit host-filesystem assumption.

Register native executable tests on Linux, Windows/Wine, and Android through one Bridge API. `ASSET_DIRECTORY` becomes the test working directory on Linux and Windows; Android copies that directory to the device and runs from the deployed copy. `RUNTIME_TARGETS` identifies additional shared libraries to deploy explicitly. On Windows, Bridge also stages CMake-discovered DLLs and supported LLVM-MinGW compiler runtimes alongside the executable after it builds. On Android, Bridge pushes the explicit libraries alongside the executable and sets `LD_LIBRARY_PATH`. No build or configuration happens during CTest.

```cmake
include(external/bridge/cmake/BridgeNativeTest.cmake)
bridge_add_native_test(
    NAME game.unit
    TARGET GameTests
    RUNTIME_TARGETS SDL3::SDL3-shared
    ASSET_DIRECTORY "${CMAKE_BINARY_DIR}/assets"
)
```

Android's native test runner does not provide an Activity or Java-side SDL initialization. Tests requiring that lifecycle need an APK-based harness. A missing asset tree, runtime library, or failed deployment is an error rather than a skipped test.

### SDL3 APK packaging

Bridge can package an existing SDL3 Android shared-library target as a development APK. The consuming project still owns its targets. On Android, SDL requires the application entry point to live in a shared library that is loaded as `libmain.so`; Bridge does not rewrite an executable target into that form.

```cmake
add_library(main SHARED main.cpp)
target_link_libraries(main PRIVATE SDL3::SDL3)

include(external/bridge/cmake/BridgeSDL.cmake)
include(external/bridge/cmake/BridgeAndroidPackaging.cmake)
bridge_require_sdl(VERSION "3.2.0...<4.0" EXTERNAL_NAME sdl)
bridge_add_sdl_android_application(
    ALL
    TARGET game_apk
    APPLICATION_ID com.example.game
    APPLICATION_NAME "Example Game"
    MAIN_TARGET main
    TARGET_API 36
    COMPILE_API 36
    ASSET_DIRECTORY "${CMAKE_SOURCE_DIR}/assets"
)
```

`TARGET_API` and `COMPILE_API` are required for Android packaging, including through `bridge_add_sdl_application()`. The application selects both in source-controlled configuration. Bridge requires the exact compile platform's `android.jar`; a newer installed platform is not a substitute. The target level is manifest metadata and does not need a separate installed platform when it differs from the compile level. `MIN_API` defaults to the effective native API selected by the NDK toolchain (`ANDROID_PLATFORM_LEVEL`, not the legacy toolchain's `CMAKE_SYSTEM_VERSION` sentinel) and cannot be lower than that API. Packaging rejects an unavailable or invalid effective native API. Bridge requires `MIN_API <= TARGET_API <= COMPILE_API`. `GLES_VERSION` defaults to `3.0`, declares a required OpenGL ES feature, and accepts another `major.minor` version or `none` to omit the feature.

`ASSET_DIRECTORY` copies the directory contents into the APK's `assets/` tree. `RUNTIME_TARGETS` can name additional shared-library targets that must ship beside `libmain.so` and `libSDL3.so`. Bridge rejects duplicate packaged targets and fails if two runtime libraries would overwrite the same staged library name. The packaging target exposes its APK path through the `BRIDGE_ANDROID_APK` target property.

The packaging path uses a build-local debug signing key. **Debug signing does not make an APK debuggable.** The optional `DEBUGGABLE` flag to `bridge_add_sdl_android_application()` (also forwarded by `bridge_add_sdl_application()` on Android) sets `android:debuggable="true"`. Without it, Bridge writes `android:debuggable="false"` explicitly, even in a CMake Debug build. Use this flag only for development and test APKs that need `adb shell run-as` to retrieve app-owned files. It is independent of optimization or build type, so an optimized Release benchmark can still use `run-as` without making shipping APKs debuggable. Production signing, store packaging, and multi-ABI distribution remain separate concerns.

The optional `APPLICATION_CATEGORY` argument to `bridge_add_sdl_android_application()` (also forwarded by `bridge_add_sdl_application()` on Android) sets the manifest's `android:appCategory`. It must be one of Android's categories: `accessibility`, `audio`, `game`, `image`, `maps`, `news`, `productivity`, `social`, or `video`. Without it, the manifest declares no category. `bridge_add_sdl_application()` rejects an invalid category on every platform. A game should pass `game`: for apps targeting API 36 or later, Android ignores orientation, resizability, and aspect-ratio restrictions on displays at least 600dp wide, such as tablets and unfolded foldables, and games are exempt.

The APK build graph separates Java compilation/DEX generation, launcher resource compilation, and APK assembly. Native library or asset changes do not recompile Java or icons. Java source additions and removals, missing generated resources, and changes to the selected tools trigger the affected build steps. The current SDL glue uses a single `classes.dex`; unexpected additional DEX files are rejected rather than dropped. The shared packaging script also supports protobuf resource linking for future bundle producers, and the separate host bundle assembly script consumes the shared resource sources.

APK assembly stages a fresh payload, aligns it with `zipalign -P 16`, signs a candidate with the existing build-local debug key, verifies it with `apksigner`, and replaces the APK only after successful verification. A failed build can leave the previous successful development APK on disk; it is not the result of that failed invocation. This is not the production distribution publication protocol. No release credentials are used by these steps.

### Native bundle input producer

Opt in for a shipping Android application in a single-config RelWithDebInfo build. The producer reuses the application's native library, DEX and generated resource targets, but does not depend on the development APK or generate a signing identity. It requires host Python 3.9 or newer, the toolchain's `CMAKE_OBJCOPY`, and the NDK's `meta/system_libs.json`.

```cmake
bridge_add_android_native_producer(
    TARGET game_native
    APPLICATION_TARGET game
    OUTPUT "${CMAKE_BINARY_DIR}/android-native-inputs.zip"
)
```

The target writes a build-local interchange ZIP, not an APK, AAB or upload artifact. Its `producer.json` records application/version/SDK identity, ABI, DEX, resource and asset digests, Java source digests, SDK and NDK metadata digests, and per-library build IDs, dependency names, symbol availability and digests. The archive contains the text `AndroidManifest.xml`, `dex/classes.dex`, generated `res/` files and `assets/`, stripped `lib/<abi>/` libraries, and byte-identical unstripped `symbols/<abi>/` libraries under their packaged names. Resource sources rather than AAPT2 compiled flats are the shared representation: compiled files may encode build-local source paths.

Bridge checks ELF64 architecture, GNU build IDs, 16 KB load-segment alignment, and declared runtime dependencies against the explicit packaged library names and NDK system library metadata at the manifest minimum API. NDK API levels may be decimal strings or JSON integers; invalid entries are rejected with the metadata path and offending value. Declare additional shared libraries with `RUNTIME_TARGETS`; a missing non-system dependency is an error, not an implicit copy from a host installation. Libraries loaded dynamically by application code still need an explicit declaration. Bridge strips only a private copy and checks that its build ID, dynamic dependency metadata and virtual load ranges still match. The main library must contain DWARF information and line sections. Dependencies without these sections are retained, reported with a warning, and identified in the manifest; section presence is not proof of complete crash symbolication.

The explicit producer target always regenerates and validates the archive from the current build inputs, while compilation and resource preparation remain incremental. It prepares the ZIP and tool sidecar before replacing their previous outputs. Failed invocations may leave previous outputs or an interrupted mixed pair, which must not be used as the new result. The host assembly script establishes cross-ABI agreement and embeds native symbol metadata. The Android coordinator records diagnostic source/tool provenance and publishes validated artifacts separately. No production bundle is provided by the native export itself.

### Unsigned app bundle assembly

Run `scripts/bridge_android_bundle.py --help` for the host-side interface. Supply both producer ZIPs, the expected application ID/version/revision and SDK levels, the exact compile SDK `android.jar`, a protobuf-capable AAPT2, LLVM objcopy, a standalone bundletool JAR supporting `PAGE_ALIGNMENT_16K` (1.17.0 or newer), and a build-local `.aab` output. Use the Google Maven AAPT2 distribution recommended for [command-line app bundles](https://developer.android.com/build/building-cmdline#bundletool). Download the [AAPT2 JAR for the host OS](https://developer.android.com/tools/aapt2#download_aapt2) and extract it, keeping the executable and any accompanying libraries together. Pass the extracted executable to `--aapt2`, not the JAR. Make the executable runnable and check `aapt2 version`. Download the standalone [bundletool release JAR](https://github.com/google/bundletool/releases), keep it intact and check `java -jar /path/to/bundletool-all.jar version`. Pass that JAR to `--bundletool`; it does not need execute permission. The Java executable defaults to `java` on `PATH`. The script does not discover a newer SDK, create credentials, invoke Gradle, or run the native producers itself.

Assembly checks the complete declared producer inventory and digests, common input equality, expected release identity and native library/symbol correspondence. It builds the base module using protobuf-linked resources and both ABI payloads, and uses LLVM objcopy to extract FULL debug metadata in the same `BUNDLE-METADATA/com.android.tools.build.debugsymbols/<abi>/<library>.dbg` layout used by the Android Gradle Plugin. It warns when a dependency has no usable symbols and checks extracted build IDs. Bundletool must validate the candidate, report the requested 16 KB alignment configuration and matching manifest identity, and preserve the expected runtime payload and symbol metadata. No source freshness proof, signing or publication is implied. The output is replaced only on success; a failed invocation leaves any previous bundle intact. Play symbol recognition and generated APK alignment and installation must be verified separately.

### Host bundle tool selection

A native producer also writes `<output>.tools.json` next to its ZIP, identifying the exact exported archive, compile SDK `android.jar`, NDK system-library metadata and LLVM objcopy, plus the configured C++ compiler and native build tool when present. The sidecar and ZIP are replaced separately; an interrupted or failed invocation may leave a mixed pair, which a reader must reject. `scripts/bridge_android_bundle_tools.py` resolves both producer sidecars, checks their archive digests and internal producer metadata, rechecks the selected tool digests and objcopy version, requires agreement between ABIs, and runs the explicitly selected Maven AAPT2, bundletool (at least 1.17.0) and host Java version commands. Run it with `--help` for the CLI. It reports paths, versions and digests, not source freshness or release acceptance.

A host coordinator may include `cmake/BridgeAndroidBundleTools.cmake` and register a check with `bridge_add_android_bundle_tools_check(TARGET ... COMPILE_API ... PRODUCER_TOOLS ...)`, passing the two build-local sidecars. Set `BRIDGE_ANDROID_BUNDLE_AAPT2` and `BRIDGE_ANDROID_BUNDLETOOL_JAR` to absolute installed tool paths in the machine environment. Nonempty CMake `FILEPATH` cache entries with the same names override the environment independently. Empty entries use the environment of the build process at invocation; the environment values are not copied into the cache. Clear an old override with `-D<variable>=` when configuring. Neither tool is required for unrelated platform builds. The target validates the selection when invoked; it does not discover a newer installed version, build native producers, read credentials or publish artifacts. An IDE must inherit the variables if no explicit cache overrides are used.

### Upload signing and signature verification

Run `scripts/bridge_android_sign_bundle.py sign --bundle /path/to/unsigned.aab --expected-fingerprint-file /path/to/application.sha256 --output /path/to/signed.aab` after successful unsigned bundle assembly and validation. Select the external upload identity using `BRIDGE_ANDROID_SIGNING_DIRECTORY`. Supply `--certificate-file` to use a public certificate outside that directory, such as one committed by the application; otherwise the signer requires `certificate.pem` beside the keystore. Supply the password through the secure prompt or the execution-time secret-manager environment variable described under manual upload-key administration. The signer uses JDK `jarsigner` with SHA-256 and RSA after checking the private key and certificate against the independent application-owned pin. It writes a separate candidate in private staging, verifies every payload entry, compares the complete payload digest inventory with the unsigned input, and replaces the requested output only on success. It neither generates credentials nor modifies the source bundle.

Run `scripts/bridge_android_sign_bundle.py verify --bundle /path/to/signed.aab --expected-fingerprint-file /path/to/application.sha256` to verify the result without credentials. Verification uses the JDK's JAR signature implementation, fully reads each payload entry, requires the single authorized certificate, checks the complete signed manifest digest and rejects missing or unexpected payload entries, extra signature metadata, unsafe or duplicate ZIP entries, and unsigned or tampered contents. This intentionally does not require public CA trust for the self-signed upload certificate. Native debug metadata is authenticated like the rest of the payload. The signature check is independent of bundletool structure validation and does not establish source freshness, production-content acceptance or publication. Validate the resulting signed AAB with bundletool separately. A failed signing operation may leave an earlier successful output; do not treat that file as the result of the failed invocation.

### Coordinated Android release

A host application coordinator can invoke `scripts/bridge_android_distribution.py` through `scripts/bridge_android_distribution.cmake` (see the Python script's `--help` for its explicit arguments). Supply the source directory, separate staging and publication directories, two existing configure/build presets and their build-tree paths, the native export target, release identity, expected public signing fingerprint, public certificate override (`--certificate-file`, when not beside the keystore), expected production assets and libraries, and the bundle tool overrides. The CMake entry point takes `OUTPUT_DIRECTORY`, `ARTIFACT_FILENAME`, either `ARGS` (a list of the remaining Python arguments) or `ARGS_FILE` (a UTF-8 file with one argument per line), and an optional `Python3_EXECUTABLE`. Supply expected production assets with repeated `--asset NAME FILE` arguments or a single `--asset-list FILE` pointing to a UTF-8 file with one asset name and absolute source file path separated by a tab per line. The two asset input forms are mutually exclusive. Run the host target in the terminal pool to permit the secure password prompt. Empty tool overrides use the same machine environment variables as the tool check. The leaf application owns its production inventory and release policy.

The coordinator delegates to ordinary CMake configure and build commands, checks both exports and tool selections, assembles and signs in staging, independently verifies the signature and signed bundle structure, and checks the expected manifest components and asset/library inventory. Asset contents must match the explicitly supplied authored files. Git revisions and dirty state, actual compiler/build-tool and bundle tool versions, public signing identity and the AAB digest are recorded in a release manifest; unavailable Git metadata and unrun device/Play/game checks are identified explicitly. This is diagnostic provenance, not a second incremental build system. Do not run overlapping builds against the same tree or edit inputs during distribution.

Use a dedicated final directory containing only the published AAB and `manifest.json`. Each invocation removes the prior manifest before removing the old AAB. The validated candidate and completion manifest are renamed into that directory on the same filesystem, with the manifest last. A directory without a completion manifest is not a release. Preserve valuable releases outside the build tree before another invocation. The coordinator does not generate development APKs, run game tests, install on devices or upload to Play. Device and storefront acceptance remain separate operations.

### Bundle-derived APK installation

Use `scripts/bridge_android_install_bundle.py` to install device-specific APKs from an existing upload-signed AAB. Supply the bundle, application-owned public fingerprint file, standalone bundletool JAR, extracted Maven AAPT2 executable, ADB, SDK zipalign and apksigner, the existing ABI build's `debug.keystore`, an explicit device serial and ABI, and a build-local `.apks` output path. Run the script with `--help` for the argument names. Build the ordinary development APK first if its build-local key does not exist. The installer never uses the production upload private key, provisions a key, or falls back to a host-global development identity.

The installer snapshots the signed bundle, verifies its authorized upload signature and bundletool structure, checks the device's primary ABI and page size, then generates a connected-device APK set with the chosen development key. It checks each APK with `zipalign -c -P 16 4` and `apksigner verify --print-certs`, checks its signer against the development certificate, and compares the selected ABI's native payload inventory and bytes against the bundle. Compressed native libraries receive an explicit warning because ZIP page alignment applies only to stored libraries. Pass `--require-16k` for a test that must run on a device reporting 16384-byte pages. Installation follows validation; the APK set replaces the output only after bundletool reports installation success. A failure does not authorize use of a previous output and may require inspecting the device's state. The script never uninstalls the app or clears its data. Resolve signature mismatches manually after deciding whether to retain local saves. Launch the installed application separately using ADB or the device launcher. This is local acceptance, not Play-managed installation or distribution publication.

### Manual Android upload-key administration

Use `scripts/bridge_android_upload_key.py` with Python 3.9 or newer and JDK 11 or newer on a POSIX host. This is an explicitly invoked administrative script, not part of the APK build graph. The consuming application chooses a private directory outside its source and build trees and supplies its Android application ID. Bridge refuses to overwrite an existing directory, even if it is empty. Native Windows ACL enforcement is not implemented; the script refuses to run there rather than claiming its private-file permissions are secure.

```sh
python3 scripts/bridge_android_upload_key.py provision /path/to/new/upload-identity --application-id com.example.game
python3 scripts/bridge_android_upload_key.py inspect /path/to/new/upload-identity
python3 scripts/bridge_android_upload_key.py inspect /path/to/new/upload-identity --expected-fingerprint-file /path/to/public-pin.sha256
```

Provisioning uses `keytool` to generate a PKCS#12 keystore (`keystore.p12`, alias `upload`) with a 3072-bit RSA key, SHA-256 certificate signature, and 36,525-day validity (approximately 100 years). It exports `certificate.pem`, then verifies that the certificate matches the keystore and that the private key can sign a challenge verified by that certificate. Inspection reports the certificate's SHA-256 fingerprint and UTC expiry, without modifying either file. Authorization requires an independently committed public fingerprint; an application ID is only a certificate label. The optional pin file accepts one 64-digit hex fingerprint, with or without colon separators, and ignores blank lines and `#` comments. An absent or invalid pin is an error when verification is requested.

Existing identities created with the former filenames `upload.p12` and `upload-certificate.pem` must be renamed to `keystore.p12` and `certificate.pem` before inspection or signing, or the public certificate may be placed elsewhere and selected explicitly with `--certificate-file`. Keep the contents and the internal `upload` alias unchanged; this is a filesystem rename, not a key rotation. Bridge requires the new private filename and never searches for the old files. An explicitly selected certificate must exist, be a regular file, and match the keystore; Bridge does not fall back to the adjacent certificate if that selection fails.

Provisioning creates missing parent directories with owner-only access and leaves existing parent permissions unchanged. The identity directory is created exclusively with owner-only access. Choose a trusted parent directory that other users cannot rename or replace. The private keystore must also exclude group and other access. Set `BRIDGE_ANDROID_SIGNING_DIRECTORY` at execution time to omit the directory argument. This variable and the password variable describe the current release, not a global developer identity. For multiple projects, select them in a dedicated release shell, a project-specific launcher or a secret manager. A local shell source file outside the repository is one option; Bridge neither requires nor automatically loads such a file. The script securely prompts for a password (with confirmation on provision), or reads `BRIDGE_ANDROID_SIGNING_PASSWORD` supplied at execution time by a trusted secret manager or release launcher. Passwords are not stored by the script or passed in process arguments; only the JDK child that needs the secret receives its value through the environment. Avoid supplying secrets through shell history. Use a strong unique password and maintain an independent encrypted backup of the keystore and public certificate, with the password recoverable from a secure store. Keep the password in a password manager, separate from the keystore. Share only the exported public certificate or fingerprint. A failed or interrupted provision may leave a private directory with a valid key; inspect it before moving or removing it. Never automatically generate a replacement for a missing production key.

#### Restore an upload identity

Restore the original `keystore.p12` from backup into a private directory outside the source and build trees, under a trusted parent. Restore `certificate.pem` alongside it or use `--certificate-file` to select the original public certificate from a trusted location, such as the application repository. Backup services may not preserve POSIX permissions. Restrict the restored directory and keystore before inspecting or signing with the identity. Use a fresh POSIX shell without an inherited password override, and substitute the actual restored directory and application-owned fingerprint file:

```sh
unset BRIDGE_ANDROID_SIGNING_PASSWORD
chmod 700 /path/to/restored/upload-identity &&
    chmod 600 /path/to/restored/upload-identity/keystore.p12 &&
    python3 scripts/bridge_android_upload_key.py inspect /path/to/restored/upload-identity --expected-fingerprint-file /path/to/public-pin.sha256
```

The public certificate does not require owner-only permissions, but it must be a regular file, not a symlink. Inspection and bundle signing check the directory and both identity files before requesting or reading the password, then repeat those checks during password-dependent identity verification. These checks do not make concurrent replacement safe; keep the identity under a trusted parent and do not change its files during inspection or signing. Enter the recovered password and require the inspection to pass against the independently committed pin. Then select the restored identity for a test signing operation on a validated unsigned bundle and verify its signature against the same pin. Do not publish a new release merely to test recovery. Never provision a replacement key or change the pin to make a failed recovery pass. Securely retain or remove the restored private copy when finished.

### Android application runner

Bridge can attach a developer run target to a packaged Android application. The run target depends on the APK, selects a compatible online device when invoked, installs or updates the package, stops any previous instance, and launches its Android activity. Device selection follows the same rule as headless execution: if more than one compatible device is online, set `BRIDGE_ANDROID_SERIAL`.

```cmake
include(external/bridge/cmake/BridgeAndroidRun.cmake)
bridge_add_android_run_target(
    TARGET game_run
    APPLICATION_TARGET game_apk
)
```

Then build and launch with one command:

```sh
cmake --build --preset android-arm64-debug --target game_run
```

The run target is developer tooling, not a test. It may build its APK dependency before installing it. CTest continues to execute only artifacts that the normal build graph has already produced.

### Application icons and Linux desktop integration

Bridge accepts one directory of consumer-rendered icon images. Filenames describe the image content, not the target platform: `opaque/<size>.png` has a solid background, `transparent/<size>.png` has the same standalone artwork with alpha, `adaptive/<size>.png` has transparent Android safe-area artwork, and `monochrome/<size>.png` has Android themed-icon artwork. The opaque and transparent families each contain sizes 16, 24, 32, 48, 64, 72, 96, 128, 144, 192, 256, and 512. The adaptive and monochrome families each contain sizes 108, 162, 216, 324, and 432. Every image must be square, non-interlaced, 8-bit RGB or RGBA PNG with the expected dimensions. Bridge checks all 34 images at configuration time and rechecks them when generating Windows or Android packages. No image is resized. Windows icon embedding requires no Python: CMake checks PNG headers and dimensions, but does not check CRCs or compressed pixel data. Android packaging and Linux icon installation use Python 3 for full PNG validation.

Bridge chooses the family for each platform: Android legacy launcher resources use `opaque/`, Android adaptive foregrounds use `adaptive/`, and Android themed icons use `monochrome/`. Windows executables embed six `RT_ICON` resources containing the original `transparent/` PNGs (16, 24, 32, 48, 64, and 256) and one `RT_GROUP_ICON` resource that links them. Linux installs `transparent/` files flat under `bin/icons/` for SDL window icons. When desktop integration is enabled, the same PNGs are also installed under hicolor directories. Other icon families and source-only documentation are not installed. The `ICON_DIRECTORY` argument always names the root of the complete family tree; platform callers do not select a family themselves.

For Android, add the following arguments to `bridge_add_sdl_android_application`:

```cmake
ICON_DIRECTORY "${CMAKE_SOURCE_DIR}/assets/icons"
ADAPTIVE_ICON_BACKGROUND_COLOR "#070508"
```

Bridge copies `opaque/` images into density-specific legacy launcher resources, creates adaptive foreground and monochrome layers from `adaptive/` and `monochrome/`, supplies the solid background color, and compiles resources with AAPT2. The manifest points to `@mipmap/ic_launcher`. Consumers may omit both icon arguments to build without an application icon; supplying only one is an error.

For a Windows executable, use:

```cmake
include(external/bridge/cmake/BridgeApplicationIcons.cmake)
bridge_embed_win32_application_icon(
    TARGET game_exe
    ICON_DIRECTORY "${CMAKE_SOURCE_DIR}/assets/icons"
)
```

Bridge uses CMake and the Windows resource compiler to embed the PNGs directly into the consumer-owned Windows executable; it does not generate an `.ico` file. The public `bridge_embed_win32_application_icon()` macro enables RC at directory scope when needed and then delegates to an implementation function. A Windows project that enables C or C++ normally already has RC enabled. If a project does not, calling the macro from inside a CMake function fails explicitly because RC cannot be enabled for the target's directory from there.

For Linux desktop installation, use:

```cmake
include(external/bridge/cmake/BridgeApplicationIcons.cmake)
bridge_install_linux_desktop_application(
    TARGET game_exe
    APPLICATION_ID com.example.game
    APPLICATION_NAME "Example Game"
    CATEGORIES Game
    ASSET_DIRECTORY "${CMAKE_SOURCE_DIR}/assets/runtime"
    RUNTIME_TARGETS game_runtime SDL3::SDL3
    ICON_DIRECTORY "${CMAKE_SOURCE_DIR}/assets/icons"
)
```

Use `bridge_require_sdl(VERSION <range> [EXTERNAL_NAME sdl])` once before constructing SDL applications; repeated requirements are checked against the resolved version. Bridge calls Canon, applies the required Android shared-library configuration, and retains the source directory for matching Android Java glue. The caller supplies its SDL version requirement but does not pass SDL targets or source paths to the application helpers. Include and use Bridge's SDL module only for programs that need SDL; Bridge's generic build and packaging helpers do not require it.

On Linux, `BRIDGE_SDL_RUNTIME=bundle` (the default) installs SDL alongside the application even when the SDL target is imported. `BRIDGE_SDL_RUNTIME=system` expects the deployment runtime to supply SDL and does not install it. `SDL_RUNTIME bundle|system` can override the setting for an individual `bridge_add_sdl_application()`. The generic `bridge_install_linux_desktop_application()` also accepts `SYSTEM_RUNTIME_TARGETS` and rejects a library declared both system-provided and bundled. The main application library and unrelated `RUNTIME_TARGETS` remain installed, including imported libraries. Android APKs and Windows distributions always package SDL; they cannot use the system-runtime policy.

This installs the executable, its explicit shared runtime targets, optional runtime assets, and flat runtime icons under `bin/icons/`. `BRIDGE_LINUX_DESKTOP_INTEGRATION=install` (the default) also installs `com.example.game.desktop` under `share/applications` and the `transparent/` PNGs renamed to the application ID under hicolor directories. `BRIDGE_LINUX_DESKTOP_INTEGRATION=none` omits both desktop resources while keeping runtime icons. `DESKTOP_INTEGRATION install|none` overrides the policy for an individual application. The Steam Linux preset selects `none`; regular Linux installations retain desktop integration. Executable and packaged-library RPATHs are relative to the installation prefix; the host still provides system libraries. `CATEGORIES`, `ASSET_DIRECTORY`, and `RUNTIME_TARGETS` are optional. The application should use the same ID in its window-system metadata so Wayland can associate its window with the desktop entry. `SDL_SetWindowIcon()` remains the consumer's responsibility and is separate from the installed desktop icons.


## Windows signed distributions

`bridge_add_windows_signed_packages()` in `cmake/BridgeWindowsDistribution.cmake` registers a host-side packaging target that installs one component into a build-local staging directory, signs its PE files, then packages the same verified payload with CPack ZIP and/or NSIS64. Pass application-owned PE paths through `OWNED` and the targets and files required for installation through `DEPENDS`. Keep unsigned development packaging and normal compilation independent. Once packaging succeeds, the consumer can use `bridge_add_distribution_target()` to publish the completion manifest with final artifact digests.

The Linux release host needs Python 3.9 or newer, Jsign with Azure Artifact Signing support, and osslsigncode with CA and timestamp verification. NSIS64 additionally needs NSIS 3.08 or newer. Select authentication with `BRIDGE_WINDOWS_SIGNING_AUTH`: `azure-cli` (the default, requiring Azure CLI and `az login`) or `service-principal` (requiring Jsign support for `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, and `AZURE_CLIENT_SECRET`). These modes do not fall back to one another. Select the approved Public Trust profile at execution time using `BRIDGE_WINDOWS_SIGNING_ENDPOINT`, `BRIDGE_WINDOWS_SIGNING_ACCOUNT`, and `BRIDGE_WINDOWS_SIGNING_PROFILE`. Independently authorize the exact expected publisher subject using the consumer's committed `EXPECTED_SUBJECT_FILE` supplied to `bridge_add_windows_signed_packages`, or `BRIDGE_WINDOWS_SIGNING_SUBJECT` for consumers without a pin. When a file is supplied, any conflicting environment subject is rejected. Select verified public root PEMs with `BRIDGE_WINDOWS_SIGNING_CA_FILE` and `BRIDGE_WINDOWS_TIMESTAMP_CA_FILE`. These are release policy, not credentials. Already signed external PE dependencies are preserved only if verification succeeds against the separately configured `BRIDGE_WINDOWS_THIRD_PARTY_CA_FILE`. The selected timestamp roots must cover their timestamps too.

In Azure CLI mode, Jsign receives a short-lived token through its subprocess environment. In service-principal mode, Jsign obtains its own token from the supplied service-principal credentials. Keep the secret in a password manager and supply it only at execution time; do not put it in a CMake variable, command argument, or shell source file. Both modes use RFC 3161 timestamping. Bridge verifies the signer, digest, trust and timestamp with osslsigncode before replacing any staged file. Verification requires explicit success for one primary signature and its timestamp; osslsigncode warnings remain visible. NSIS uses a fail-closed `!uninstfinalize` hook and the resulting signed uninstaller is retained in the staging directory for installed-payload comparison. CPack's generated staging input must match the signed stage byte-for-byte. ZIP content is checked against that inventory; the outer installer is signed and verified after compilation. The consumer still owns the final platform-specific package and installed-runtime audits. See `scripts/bridge_windows_sign.py --help` and `scripts/bridge_windows_distribution.py --help` for manual diagnostic operations.
