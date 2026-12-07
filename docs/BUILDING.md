# Building and verifying

## Prerequisites (as found on the development machine)

| Component | Version | Why |
| --- | --- | --- |
| Visual Studio 2019 | 16.11 (`D:\VS2019`), MSBuild 16 | Required solution format and build driver |
| VS2015 C++ toolset (v140) | `cl.exe` 19.00.24215.1 for x64 | Exact compiler recorded in the reference Rich header (build 24215) |
| Windows SDK | 10.0.10586.0 | Pinned. The original SDK version is not yet established. Nothing matched so far depends on SDK codegen |
| Python | 3.10+ with `capstone` 5 (`pefile` optional) | Matching and report tools |
| Reference EXE | SHA-256 `9731a6b5…eb449102` at `2.5/2.5/FortniteGame/Binaries/Win64/` (repository-relative) | Local only, never committed |

Other installations: `FNGC_MSBUILD` names the MSBuild to use instead of the default path. MSBuild 15
also builds the solution with v140. The v140 component of later Visual Studio installers is
`cl.exe` 19.00.24247.2, which is not a substitute for matching: with the engine built,
`compare.py --check` gives 63,135 exact against the 63,291 recorded with 24215.1 (measured
2026-12-01 with SDK 10.0.10586.212). Every non-engine manifest equals its record; the 156 lost are
engine functions whose bytes or inlining differ. Do not rewrite manifests from such a build.

## Build

```
"D:\VS2019\MSBuild\Current\Bin\MSBuild.exe" FortniteGameCode\FortniteGameCode.sln -p:Configuration=ClientShipping -p:Platform=x64
```

Objects go to `FortniteGameCode/Build/ClientShipping/obj/` (ignored by Git). The
project produces a static library: Stage 1 compares objects function by function
and links no executable yet.

## Compiler switches

`ClientShipping|x64` mirrors UE4.20 `VCToolChain.cs` for a Win64 Shipping module
built with VS2015, optimized, without LTCG, exceptions or RTTI:

`/c /Zc:inline /Oi /Gy /Zm850 /wd4819 /source-charset:utf-8 /execution-charset:utf-8 /Ox /Ot /Ob2 /D_HAS_EXCEPTIONS=0 /Z7 /MD /bigobj /fp:fast /Zo /Zp8 /W4 /wd4456 /wd4458 /wd4459 /wd4463 /wd4838 /TP /GS /GR-`
plus `_WIN32_WINNT=WINVER=0x0601`, `_CRT_STDIO_LEGACY_WIDE_SPECIFIERS=1` and `UE_BUILD_SHIPPING=1`.

One deviation: the project builds with `/Zi` instead of `/Z7`. With the vtable model, every
class in `Classes.gen.h` is polymorphic. `/Z7` then writes an `LF_VFTABLE` type record per
class into every object, about 19 MB per unity unit. 804 such objects exceed the 4 GB limit
of the `.lib` format. `/Zi` writes the types once to the project PDB. Debug information is
not matched. Compiled with each format, a unity unit's 269 non-debug sections (contents,
characteristics, relocations by symbol) were identical.

The evidence for `/GS` is that 10,095 unwind records share one handler, which fits
`__GSHandlerCheck`. Recovered modules are compiled as unity translation units
(`Module.<Name>.cpp`) only where cross-file inlining evidence requires it. The
documented example is D3D11RHI.

`tools/matching/msvc.py` runs the same compiler with the same switches on a single
file, for quick experiments.

## Decrypted reference (local, optional but needed for most matches)

Function bodies in the shipping EXE are encrypted on disk. Supply a decrypted image of the
same build: a PE-file dump, a raw module-region dump or a full-memory `.dmp`. Then run

```
python tools/matching/ingest_dump.py --dump <path>
```

It validates the image against the original's plaintext data and writes the normalized
image to `local-output/reference-dump/` (ignored). Only hashes and statistics go to
`analysis/decrypted-reference.json`. Never commit the dump or the normalized image.

## Generated code

`FortniteGameCode/Source/Generated/UHT/**` and `analysis/functions-uht-*.json` are produced
from the reference's reflection data. Regenerating them needs the decrypted image. Run the
tools in this order:

```
python tools/analysis/reflection.py      # analysis/reflection-natives.json
python tools/analysis/unity_order.py     # analysis/unity-order.json (unity source order, units, vector constants)
python tools/codegen/uht_creators.py     # class fragments: StaticRegisterNatives, creators, constructor
python tools/analysis/natives.py         # analysis/native-implementations.json (needs uht-creator-symbols.json)
python tools/analysis/vtables.py         # analysis/vtables.json: class vtables, named slots
python tools/codegen/uht_structs.py      # USTRUCT fragments
python tools/codegen/uht_enums.py        # UENUM fragments (constructor, .staticenum, .defer)
python tools/codegen/attribute_getters.py  # GameplayAbilities attribute getters (before uht_classes.py: their class hooks)
python tools/codegen/uht_classes.py      # Classes.gen.h (with vtable slots and exec thunks), IMPLEMENT_CLASS fragments
python tools/codegen/uht_packages.py     # package-scope delegates, package constructors (init.gen.cpp)
python tools/codegen/unity.py            # Unity/*.gen.cpp: fragments in recovered order
```

Only `Source/Generated/UHT/Unity/*.gen.cpp` and `Source/Generated/Natives/*.natives.cpp` are
compiled. The latter hold the native accessors (`uht_classes.py`, `uht_accessors.py`), one unit
per package, apart from the thunks that call them. Each unity unit `#include`s per-item
fragments in the order of the original unity file, after `UnityPrologue.h`, a stand-in for
the engine headers' namespace-scope objects. Each unit first defines its `StaticEnum`
functions (`.staticenum` fragments), before the prologue. The `StaticEnum`s and registration
objects of each run of consecutive enums are compiled in a unit of their own (`<unit>.s<k>`).

The generators rewrite only files whose content changed, so MSBuild recompiles only those.
The generated sources are committed, so a checkout builds without the decrypted image.

After the build, and before `compare.py`, `python tools/matching/map_callees.py` lists the
compiler-generated helpers the generated code calls (struct destructors, copy and move
members, container instances; `analysis/functions-uht-callees.json`). Each is placed by its
masked bytes or by the reference's own `TCppStructOps`, and `compare.py` then decides it like any
other entry. Without that step, callers of such helpers stay `relocation-equivalent`.

## Engine modules (bulk, from the local UE4.20 tree)

The engine's own code is compiled from the supplied engine tree (`Engine/`, local and not
tracked), not rewritten. Prerequisites beyond the above: the engine tree with its `Setup.bat`
dependencies (`Engine/Source/ThirdParty`), and the .NET Framework 4.5 targeting pack to build
UnrealBuildTool. Nothing from `Engine/` or its outputs is committed.

```
python tools/engine/ue_target.py export   # build UBT, run it for UE4Game Win64 Shipping (runs UHT)
python tools/engine/build.py --all        # compile every module's UBT actions (about 15 minutes)
python tools/engine/map.py --all          # locate the functions, write analysis/functions-engine-*.json
python tools/matching/compare.py --quiet  # decide every match
```

An engine `.cpp` whose line numbers differ in the reference (`analysis/engine-lines.json`) is
compiled through an overlay (`tools/engine/overlay.py`): a local copy under
`FortniteGameCode/Build/Engine/overlay/` with `#line` directives that give its lines the
original numbers, under the file's own name. Every other file is compiled as it is; `--plain`
compiles all of them as they are. To measure the line numbers again (a second compilation of
every action, renumbered, under `FortniteGameCode/Build/Engine/lines/`):

```
python tools/engine/lines.py measure --all   # needs the plain or current objects of build.py
python tools/engine/lines.py derive          # write analysis/engine-lines.json
```

Where Fortnite's engine declares a class differently (`docs/ENGINE_DIFFERENCES.md` #14, #16–#18),
`tools/engine/layout.py` replaces whole lines of the engine files, one line for one so that line
numbers stay. Patched headers are compiled from a mirror of their include root
(`local-output/mirro/`, every file of the root, so that MSVC's includer-directory lookups cannot
reach the original). The mirror's path is as long as the reference's
`D:\Build\++FN25\Sync\Engine\Source`, so mirrored headers' `__FILE__` literals have the
reference's size. The response files' `/I` of the root
(and of its ancestors, searched first) and the wrappers' includes name the mirror, and
`/showIncludes` fails a unit that still opens an original file of a mirrored root. Patched
`.cpp` files compile through overlays. Each patch names its original line by a hash, so a
changed engine tree stops the build instead of being patched elsewhere:

```
python tools/engine/layout.py                # check every patch against the local engine tree
```

- `ue_target.py export` pins UBT to the reference's toolchain in
  `Engine/Saved/UnrealBuildTool/BuildConfiguration.xml` (VS2015 v140, SDK 10.0.10586.0) and
  runs it with `-JsonExport -SkipBuild`. UBT then builds and runs UnrealHeaderTool and writes,
  per module, the unity files and the compiler response files it would use
  (`Engine/Intermediate/Build/Win64/UE4/Shipping/<Module>/`).
- `build.py` runs those actions with three changes that do not alter code (besides the
  overlays and layout patches above; `--plain` drops both): objects go to
  `FortniteGameCode/Build/ClientShipping/obj/Engine/<Module>/`, no precompiled header (the
  wrapper header is still force-included) and no debug information. The wrappers carry the
  definitions; the project's (`ue_target.PROJECT_DEFINITIONS`: logging in shipping) are applied
  to copies.
- `map.py` proposes addresses; `compare.py` decides. Engine entries depend on the local engine
  tree: without it they compare as not compiled.

Diagnostics: `python tools/engine/nearmiss.py <Module>` classifies the first difference of
unplaced functions against their most similar same-length reference function.

## Verify

```
python tools/matching/compare.py --build    # rebuild, compare, update analysis/functions.json
python tools/matching/compare.py --check    # fail if recorded results are stale
python tools/progress/generate.py           # regenerate docs/images/byte-match-progress.svg
python tools/progress/generate.py --verify  # fail if the SVG is stale or the manifest inconsistent
python tools/matching/selftest.py           # all of the above plus synthetic unwind tests
python tools/matching/regressions.py        # match-state changes against HEAD; exit 1 if an exact match was lost
python tools/matching/check_layouts.py      # Classes.gen.h class and struct sizes, member offsets and tiling against the reference
python tools/matching/map_callees.py        # after a build: helpers the generated code calls (analysis/functions-uht-callees.json)
python tools/matching/match_queue.py        # analysis/match-queue.json: non-exact functions grouped by cause
python tools/analysis/module_split.py       # analysis/module-split.json: engine, game, third-party and EH-tail shares
python tools/engine/vtable_shifts.py        # where our engine vtables' slots stop lining up with the reference's
```

Re-running a generator that only changes evidence (`analysis/uht-*-symbols.json`) needs no
rebuild: `python tools/matching/compare.py --quiet` recomputes every result from the existing
objects. Reconstruction, compilation and byte matching are tracked as separate stages:
`generate.py` prints them under `pipeline` (reconstructed, compiled, exact, needs investigation).
`compare.py --dump-observations <file>` also writes the final leave-one-out observations as
JSON, for studying layout rules offline without a full run per idea. The file holds reference
addresses, so keep it outside the repository.

## IDA (optional)

```
"C:\Program Files\IDA Professional 9.4\idat.exe" -A -L<log> -S"tools/ida/export_metadata.py <out.json>" <binary>
```

`idat` returned exit code 173 even after a successful export. Check the JSON and log
instead of the exit code. Databases (`*.i64`, `*.id*`) stay local.
