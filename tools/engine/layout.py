"""Class layouts of Fortnite's engine fork where public UE4.20.0 declares them differently.

Each entry of PATCHES replaces whole lines of an engine file, one line for one, so that every
other line keeps its number (__LINE__, analysis/engine-lines.json). An original line is named
by a hash of its stripped text, so the engine's text stays in the local tree, and a patch
whose line has moved or changed stops the build instead of applying elsewhere. A replacement
is literal text (placeholders, emptied macros), DEVIRTUALIZE (the original line without its
first `virtual `), or a tuple of original line numbers and literals, joined by spaces (moving
a declaration: the text comes from the local tree too). Every entry records its evidence
(docs/ENGINE_DIFFERENCES.md has the measurements).

Headers are patched through a mirror. Every file of an include root that holds a patched
header is copied to the mirror (MIRROR, below: local-output/, as long as the reference's root), and the response
file's /I of the root and the force-included wrappers' absolute includes point at the copy.
The whole root is copied because MSVC looks up a quote include in the including file's
physical directory and those of the files that included it before the /I paths: a single
copied file would still find its neighbours, and they theirs, in the original tree. build.py
passes /showIncludes and fails a unit that opens an original file of a mirrored root.
A root is a module's Public or Classes directory, or its Private directory for a patched
private header (D3D11's and D3D12's FDynamicRHI). The module's own .cpp files lie in a
Private root and would find its original headers beside them, so tools/engine/overlay.py
compiles each of them through an overlay (its own line numbers and __FILE__) whose quote
includes name the mirror's copies.

The copies carry no #line directive. A copied header's __FILE__ is therefore its path in the
mirror (it reaches objects only through PURE_VIRTUAL stubs and the like, whose literal the
reference holds under D:\\Build\\++FN25\\Sync anyway). A #line naming the original instead
changes the order in which MSVC 19.00 allocates a unit's static data, also for definitions in
.cpp files: with the files unchanged, a #line in the mirrored headers alone moved Slate's
EditorLayoutsSectionName (LayoutService.cpp) to the front of its .data; with the patches, it
moved eight of Engine unit 14's first statics (FExternalTextureRegistry::Get depends on their
order), where without it two adjacent ints swap. Without #line and without patches the mirror
leaves objects as they were.
Lambda and anonymous-namespace names follow the translation unit, not the header's path.
Patched .cpp files are compiled through tools/engine/overlay.py's overlays. The engine tree
itself is never modified.

UHT's generated files (Engine/Intermediate/Build/Win64/UE4/Inc/<Module>/) are patched too,
where the reference lacks reflection data public 4.20 generated for a member or delegate:
their keys are "Intermediate/..." (relative to Engine/). UBT's unity files include the
.gen.cpp files by absolute path, and a patched one is compiled through an overlay like an
engine .cpp. A Blank(last) entry empties lines n to last, a run of generated code the
reference does not have; its hash is of the whole run. Generated headers are not patched
(their directory is no Public, Classes or Private root): a delegate's macros there expand
only where the patched engine header invokes them.

    python tools/engine/layout.py            # check every patch against the local engine tree
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
import threading
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ue_target as T  # noqa: E402

REFERENCE_SOURCE_ROOT = r"D:\Build\++FN25\Sync\Engine\Source"


def _mirror_dir() -> Path:
    """Where the mirror lives: a directory whose absolute path is exactly as long as the
    reference's Engine/Source root, so that a mirrored header's __FILE__ (the root, then the
    path below it) has the reference's length and its literal the reference's size. Under the
    ignored local-output/ when that fits, else in the build directory (lengths then differ)."""
    base = T.ROOT / "local-output"
    n = len(REFERENCE_SOURCE_ROOT) - len(str(base)) - 1
    if n >= 1:
        return base / ("mirror" + "_" * max(0, n - 6))[:n]
    return T.BUILD_DIR / "overlay" / "include"


MIRROR = _mirror_dir()
HEADER_SUFFIXES = {".h", ".inl", ".hpp"}
MIRROR_FORMAT = 2          # what a mirrored file holds besides its patches (2: nothing)

DEVIRTUALIZE = "-virtual"
# The original line made a plain member function: its first `virtual` (any whitespace after it)
# and every `final` and `override` specifier removed, and a pure specifier `= 0` dropped. For
# declarations DEVIRTUALIZE cannot rewrite: a tab after `virtual`, `final override`, `= 0`, or an
# override written without `virtual`.
NONVIRTUAL = "-nonvirtual"


class Blank(NamedTuple):
    """Lines n to last (1-based, inclusive) made empty: generated code the reference does not
    have. The entry's hash is block_hash of those lines."""
    last: int


GENERATED = "Intermediate/"   # key prefix of UHT's generated files (relative to Engine/)


def uht_object_function(cls: str, func: str, member: str, member_class: str,
                        property_flags: int, function_flags: int) -> str:
    """UHT 4.20's .gen.cpp records of a UFunction of cls whose one parameter or return value
    (member) is an object pointer of member_class, as one line and as the shipping
    configuration compiles them (no metadata): for a UFunction the reference reflects and
    public 4.20 does not. The flags are the reference's."""
    s, parms, p = f"Z_Construct_UFunction_{cls}_{func}", f"{cls[1:]}_event{func}_Parms", "UE4CodeGen_Private::"
    return (f"struct {s}_Statics {{ struct {parms} {{ {member_class}* {member}; }}; "
            f"static const {p}FObjectPropertyParams NewProp_{member}; "
            f"static const {p}FPropertyParamsBase* const PropPointers[]; "
            f"static const {p}FFunctionParams FuncParams; }}; "
            f"const {p}FObjectPropertyParams {s}_Statics::NewProp_{member} = {{ {p}EPropertyClass::Object, "
            f"\"{member}\", RF_Public|RF_Transient|RF_MarkAsNative, (EPropertyFlags)0x{property_flags:016x}, 1, "
            f"nullptr, STRUCT_OFFSET({parms}, {member}), Z_Construct_UClass_{member_class}_NoRegister, "
            f"METADATA_PARAMS(nullptr, 0) }}; "
            f"const {p}FPropertyParamsBase* const {s}_Statics::PropPointers[] = {{ "
            f"(const {p}FPropertyParamsBase*)&{s}_Statics::NewProp_{member}, }}; "
            f"const {p}FFunctionParams {s}_Statics::FuncParams = {{ (UObject*(*)())Z_Construct_UClass_{cls}, "
            f"\"{func}\", RF_Public|RF_Transient|RF_MarkAsNative, nullptr, (EFunctionFlags)0x{function_flags:08x}, "
            f"sizeof({parms}), {s}_Statics::PropPointers, ARRAY_COUNT({s}_Statics::PropPointers), 0, 0, "
            f"METADATA_PARAMS(nullptr, 0) }}; "
            f"UFunction* {s}() {{ static UFunction* ReturnFunction = nullptr; if (!ReturnFunction) {{ "
            f"{p}ConstructUFunction(ReturnFunction, {s}_Statics::FuncParams); }} return ReturnFunction; }}")


def uht_native_bool(cls: str, prop: str, member: str, property_flags: int) -> str:
    """UHT 4.20's SetBit function and record of a reflected native bool of cls (a bool member,
    not a bitfield), as one line: where the reference reflects as a bool what public 4.20 declares
    as a bitfield or as editor-only data. prop is the reflected name, member the C++ one."""
    s, p = f"Z_Construct_UClass_{cls}_Statics", "UE4CodeGen_Private::"
    return (f"void {s}::NewProp_{prop}_SetBit(void* Obj) {{ (({cls}*)Obj)->{member} = 1; }} "
            f"const {p}FBoolPropertyParams {s}::NewProp_{prop} = {{ {p}EPropertyClass::Bool, \"{prop}\", "
            f"RF_Public|RF_Transient|RF_MarkAsNative, (EPropertyFlags)0x{property_flags:016x}, 1, nullptr, "
            f"sizeof(bool), {p}ENativeBool::Native, sizeof({cls}), &{s}::NewProp_{prop}_SetBit, "
            f"METADATA_PARAMS(nullptr, 0) }};")


def uht_float_property(cls: str, prop: str, member: str, property_flags: int) -> str:
    """UHT 4.20's record of a reflected float of cls, as one line (see uht_native_bool)."""
    s, p = f"Z_Construct_UClass_{cls}_Statics", "UE4CodeGen_Private::"
    return (f"const {p}FFloatPropertyParams {s}::NewProp_{prop} = {{ {p}EPropertyClass::Float, \"{prop}\", "
            f"RF_Public|RF_Transient|RF_MarkAsNative, (EPropertyFlags)0x{property_flags:016x}, 1, nullptr, "
            f"STRUCT_OFFSET({cls}, {member}), METADATA_PARAMS(nullptr, 0) }};")


# path relative to Engine/Source (or "Intermediate/..." relative to Engine/, generated code)
# -> {line: (hash of the original stripped line, replacement)}
PATCHES: dict[str, dict[int, tuple[str, object]]] = {
    # UObject has no Serialize(FStructuredArchive::FRecord) overload: in the reference, every
    # UObject-derived vtable slot from Serialize(FArchive&) on is one slot (8 bytes) earlier
    # than ours, and every slot before it at the same place (ENGINE_DIFFERENCES #14). The
    # overload is the one at our slot 0xA0, between FinishDestroy and Serialize(FArchive&).
    # It is made non-virtual rather than removed, and so are UHT's per-class overrides of it
    # (324 generated classes, and UTextBuffer): the functions stay declared and defined, only
    # their vtable slots go. Removing the declarations as well changed the order in which MSVC
    # emits other units' vtables and literals (FMediaAssetsModule's vtables moved from before
    # the MEDIA literal, where the reference has them, to after LogMediaAssets) and cost the
    # functions that neighbours placed there.
    "Runtime/CoreUObject/Public/UObject/Object.h": {
        261: ("d1b6089d5612", DEVIRTUALIZE),
    },
    "Runtime/CoreUObject/Public/UObject/ObjectMacros.h": {
        1386: ("415ec74840c2", "#define DECLARE_FSTRUCTUREDARCHIVE_SERIALIZER( TClass, API ) "
                               "API void Serialize(FStructuredArchive::FRecord Record);"),
    },
    # FGCObject is its vtable pointer only, without 4.20's bReferenceAdded. The reference's
    # FStreamableManager constructor (0x0231C440) inlines FGCObject's: it skips the referencer
    # while GIsRequestingExit is set, calls AddObject otherwise, and stores no flag; its first
    # map starts at 0x8 (UAssetManager's constructor, 0x01E4B4C0, places every member after
    # the manager 8 bytes before ours). The inlined destructors (0x00278D96, 0x002DD550) remove
    # the object when GGCObjectReferencer is set and GIsRequestingExit is not.
    "Runtime/CoreUObject/Public/UObject/GCObject.h": {
        83: ("6512cd47c41c", ""),                                  # bool bReferenceAdded
        94: ("fe45eee42add", ""),                                  # bReferenceAdded = true
        145: ("a50ed2122f51", "\t\tif (GGCObjectReferencer && !GIsRequestingExit)"),
    },
    # IAssetRegistry has no such overload either: in the reference's IAssetRegistry vtable of
    # UAssetRegistryImpl, Tick is followed by one Serialize adjustor thunk, then
    # GetAllocatedSize; ours has a thunk for each overload. (A pure virtual cannot be made
    # non-virtual; UAssetRegistryImpl keeps its non-virtual one from the macro.)
    "Runtime/AssetRegistry/Public/IAssetRegistry.h": {
        350: ("4595bc70f16c", ""),
    },

    # FArchive has the interface from before structured archives (ENGINE_DIFFERENCES #19). The
    # 50 reference vtables derived from it end after 44 slots, ours after 57: no IsProxyOf
    # (Precache follows DetachBulkData), an empty function where GetCacheableArchive is, after
    # ResetCustomVersions one that sets its bool& to false and returns true (UE3's
    # IsCloseComplete), virtual IsFilterEditorOnly and IsSaveGame (their bodies test bits 23 and
    # 24 of the flags), and no Push/PopSerializedProperty, Reset or the 12 Set* setters. Its
    # members end 8 bytes earlier: FArchive::FArchive (0x011D0DA0) stores every member ours
    # stores except SerializedPropertyChain, at 0x80.
    "Runtime/Core/Public/Serialization/Archive.h": {
        681: ("ea345fd103a1", DEVIRTUALIZE),                       # IsProxyOf
        895: ("b5dde4eea16f", DEVIRTUALIZE),                       # GetCacheableArchive
        899: ("da39a3ee5e6b", "\tvirtual void FNLayout_AfterGetArchetypeFromLoader() {}"),
        1074: ("da39a3ee5e6b", "\tvirtual bool FNLayout_IsCloseComplete(bool& bHasError) { bHasError = false; return true; }"),
        1122: ("3e04ff877320", ("virtual", 1122)),                 # IsFilterEditorOnly
        1142: ("334e9e568a83", ("virtual", 1142)),                 # IsSaveGame
        1239: ("1a02973ec602", "\t\treturn nullptr;"),            # GetSerializedPropertyChain: no chain
        1253: ("99c0456eebad", DEVIRTUALIZE),                      # PushSerializedProperty
        1261: ("8460e2d0d499", DEVIRTUALIZE),                      # PopSerializedProperty
        1290: ("531dad3515eb", DEVIRTUALIZE),                      # Reset
        1468: ("05eb072e90cf", DEVIRTUALIZE), 1475: ("787026ff5949", DEVIRTUALIZE),
        1482: ("7607c84712e9", DEVIRTUALIZE), 1489: ("d0984275ed4c", DEVIRTUALIZE),
        1496: ("f597214c10e6", DEVIRTUALIZE), 1504: ("ed5b0eb9e634", DEVIRTUALIZE),
        1511: ("be07f80f8056", DEVIRTUALIZE), 1519: ("e71899f77ccb", DEVIRTUALIZE),
        1527: ("6149853d85b8", DEVIRTUALIZE), 1535: ("f33c32e1143c", DEVIRTUALIZE),
        1540: ("c1d1028fc0de", DEVIRTUALIZE), 1545: ("08d12960f55f", DEVIRTUALIZE),
        1646: ("d8d4c49a6d59", ""),                                # SerializedPropertyChain
    },
    "Runtime/Core/Public/Serialization/ArchiveProxy.h": {
        241: ("df0a6ee7578a", DEVIRTUALIZE), 246: ("1fd0232db145", DEVIRTUALIZE),
        258: ("a216a65d8c7b", DEVIRTUALIZE), 263: ("5a9389eeb338", DEVIRTUALIZE),
    },
    "Runtime/Core/Public/Serialization/ArchiveFromStructuredArchive.h": {
        33: ("5a9389eeb338", DEVIRTUALIZE),
    },
    "Runtime/Core/Public/Serialization/BitWriter.h": {
        160: ("89d3f28e8eb2", "\tvoid Reset();"),               # overrode FArchive::Reset
    },
    # The chain's uses: a local null chain in the four functions that keep it (their chain
    # branches become dead), nothing elsewhere.
    "Runtime/Core/Private/Serialization/Archive.cpp": {
        40: ("ac1d64ca1443", ""), 60: ("ac1d64ca1443", ""), 61: ("33018eb129b0", ""),
        85: ("33018eb129b0", ""), 115: ("6afb71a8cdda", ""), 168: ("6afb71a8cdda", ""),
        169: ("ac1d64ca1443", ""),
        241: ("60ba4b2daa4e", "{ const FArchiveSerializedPropertyChain* SerializedPropertyChain = nullptr;"),
        255: ("60ba4b2daa4e", "{ FArchiveSerializedPropertyChain* SerializedPropertyChain = nullptr;"),
        285: ("60ba4b2daa4e", "{ FArchiveSerializedPropertyChain* SerializedPropertyChain = nullptr;"),
        301: ("60ba4b2daa4e", "{ FArchiveSerializedPropertyChain* SerializedPropertyChain = nullptr;"),
    },

    # Classes derived from UObject whose own virtuals differ (ENGINE_DIFFERENCES #16-#18). Each was
    # aligned slot by slot against reference vtables of the class, by the bodies the slots hold.
    # A virtual the reference lacks is made non-virtual (its callers still compile); a slot the
    # reference has and public 4.20 does not is declared where the reference has it. Where no
    # name is known it is a placeholder, FNLayout_*, with the body the reference's slot holds
    # when that body is trivial.

    # USceneComponent::UpdateBounds is not virtual: the reference's slots after CalcBounds hold
    # CalcBoundingCylinder (it squares the bounds' extents), ShouldCollideWhenPlacing
    # (return false, overridden by 13 of 95 scene-component vtables) and UpdatePhysicsVolume.
    # UPrimitiveComponent's override goes with it: its own virtuals are all one slot earlier.
    "Runtime/Engine/Classes/Components/SceneComponent.h": {
        1059: ("d3d4f87e4fb0", DEVIRTUALIZE),
    },
    "Runtime/Engine/Classes/Components/PrimitiveComponent.h": {
        807: ("33bb4619d110", DEVIRTUALIZE),
    },
    # UActorComponent::OnRep_IsActive is not virtual: the reference's execOnRep_IsActive
    # (0x023C9B90) jumps to it directly, and Activate is the class's first slot.
    "Runtime/Engine/Classes/Components/ActorComponent.h": {
        282: ("57d798cba573", DEVIRTUALIZE),
    },
    # AActor has no virtual RewindForReplay: in all 376 reference AActor vtables
    # PreReplicationForReplay (overridden by ACharacter) is followed by OnRep_Instigator, which
    # AActor::execOnRep_Instigator (0x023F9910) calls at that slot.
    # AActor has no OnTakeRadialDamage (nor its FTakeRadialDamageSignature) and no
    # bReplayRewindable, and declares bNetCheckedInitialPhysicsState after RemoteRole
    # (ENGINE_DIFFERENCES #27). The reference holds neither name, nor the delegate's, while
    # OnTakeAnyDamage's and OnTakePointDamage's are there. Its AActor property records
    # (0x0440C050...) put every member from OnActorBeginOverlap on 0x10 bytes earlier, and the
    # SetBit functions of the bitfields after bRelevantForNetworkReplays store one bit lower,
    # those from bActorEnableCollision on two bits lower. AActor::PostNetReceive (0x01D9C300)
    # tests and sets bNetCheckedInitialPhysicsState at 0x86 bit 0, the byte after RemoteRole
    # (0x85). bReplayRewindable stays as an unreflected bit after it (in that byte's padding):
    # DemoNetDriver's 4.20 rewind code reads it, and nothing of the reference does.
    "Runtime/Engine/Classes/GameFramework/Actor.h": {
        41: ("924fa02afa04", ""),
        196: ("e5a967624216", ""),
        285: ("c45059aadc98", ""),
        338: ("da39a3ee5e6b", (285,)),
        339: ("5055bd28810c", (339, 196)),
        507: ("f9505f2e6d84", DEVIRTUALIZE),
        654: ("faa5a66ea595", ""),
    },
    # No OnTakeRadialDamage to broadcast (above): the reference's AActor::TakeDamage
    # (0x01DA3630, in three .pdata parts) addresses only the delegates at 0x1A0 and 0x1B0.
    "Runtime/Engine/Private/Actor.cpp": {
        2185: ("e61f5e178668", ""),
    },
    # No bReplayRewindable (above) for AWorldSettings' constructor to set.
    "Runtime/Engine/Private/WorldSettings.cpp": {
        100: ("05366e9e9e63", ""),
    },
    # UHT's reflection data for the two (above): the delegate's signature function, the two
    # property records with their PropPointers entries, and the package's singleton entry.
    GENERATED + "Build/Win64/UE4/Inc/Engine/Actor.gen.cpp": {
        37: ("6b99974beaa4", ""),
        679: ("fd79a801b6cd", Blank(742)),
        7001: ("83e06f353b9f", Blank(7004)),
        7283: ("db4a99cdd318", Blank(7287)),
        7662: ("63970d3a8ce1", Blank(7669)),
        8237: ("b1e73535bb05", Blank(8247)),
        8402: ("efd298d02ba4", ""),
        8476: ("612d4ded6b15", ""),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/Engine.init.gen.cpp": {
        37: ("6b99974beaa4", ""),
        163: ("3b0701d5bd3a", ""),
    },
    # AController declares InitNavigationControl and UpdateNavigationComponents after
    # FailedToSpawnPawn, with bodies (FindComponentByClass, then a virtual call on the
    # component); public 4.20 moved them, deprecated and empty, to the end of the class.
    # Lines 83 and 192: no OnNewPawn (see the controllers' entry further down).
    "Runtime/Engine/Classes/GameFramework/Controller.h": {
        83: ("c3fb62f93955", ""),                                      # OnNewPawn
        192: ("b9d9262cfc18", "\tFPawnChangedSignature GetOnNewPawnNotifier() { return FPawnChangedSignature(); }"),
        290: ("06c7fc1d55e2", (290, 361, 369)),
        360: ("a3b5841e4c54", ""),
        361: ("19b16de64c29", ""),
        368: ("a33dad9df3cf", ""),
        369: ("1262a37a1392", ""),
    },
    # UPathFollowingComponent has three virtuals of its own after OnActorBump (an empty one, one
    # clearing a flag bit, an empty one: the agent callbacks OnMoveBlockedBy, OnStartedFalling and
    # OnLanded, which public 4.20 declares in IPathFollowingAgentInterface), and OnNewPawn is
    # not virtual (Reset is followed by ShouldCheckPathOnResume).
    "Runtime/AIModule/Classes/Navigation/PathFollowingComponent.h": {
        385: ("829fac108be4", "virtual void FNLayout_OnMoveBlockedBy() {} virtual void FNLayout_OnStartedFalling() {} "
                              "virtual void FNLayout_OnLanded() {}"),
        602: ("7a835ccd9fd4", DEVIRTUALIZE),
    },
    # UEngine: two virtuals after ShouldThrottleCPUUsage (a function testing globals, then an
    # empty one; every following slot up to GetSpriteCategoryIndex then holds the same trivial
    # body as ours), and HandleServerTravelCommand and HandleSayCommand are not virtual
    # (HandleStreamMapCommand is followed by HandleDisconnectCommand). InitializeEyeTrackingDevice
    # is not there at all (InitializeHMDDevice is followed by RecordHMDAnalytics, and the image
    # names no eye tracker): with UEngine's members, further down.
    # UEngine's members are 4.19's (records and functions, ENGINE_DIFFERENCES #40). No
    # NavigationSystemConfigClassName (AvoidanceManagerClassName's record 0x198, ours 0x1B0), no
    # MaxES3PixelShaderAdditiveComplexityCount (MinLightMapDensity 0x5F0, ours 0x60C), none of the
    # timestep and timecode members CustomTimeStep..DefaultTimecodeFrameRate (NumPawnsAllowed-
    # ToBeSpawnedInAFrame 0x76C, ours 0x7D4); the image names none of these seven, nor
    # EngineCustomTimeStep, TimecodeProvider or STAT_Timecode. No PreRenderDelegate:
    # TravelFailureEvent, which TickWorldTravel broadcasts, is at 0x8E0 (ours 0x9C0), 0x78 more
    # than the records before it. No EyeTrackingDevice: ViewExtensions (ShutdownHMD) is 0xE0 lower
    # than ours, ActivePerformanceDataConsumers (AddPerformanceDataConsumer) 0xF0, and nothing else
    # of 0x10 lies between. CustomTimeStep, TimecodeProvider and EyeTrackingDevice stay as static
    # declarations without storage: UHT's generated header (not patched) names the first two in
    # its private-offset accessors, and the EyeTracker module, which the reference does not have,
    # reads the third.
    "Runtime/Engine/Classes/Engine/Engine.h": {
        742: ("6140add5f1d5", ""),                                     # NavigationSystemConfigClassName
        743: ("f28bf72cf816", ""),
        1098: ("da0c352a3d18", ""),                                    # MaxES3PixelShaderAdditiveComplexityCount
        1099: ("0b398e1e41a5", ""),
        1286: ("dcafb1e33af9", ""),                                    # CustomTimeStep
        1287: ("e896ca23d20f", "\tstatic UEngineCustomTimeStep* CustomTimeStep;"),
        1295: ("c8aef10acafb", ""),                                    # CustomTimeStepClassName
        1296: ("507a611524b1", ""),
        1300: ("dcafb1e33af9", ""),                                    # TimecodeProvider
        1301: ("4029d1b7a609", "\tstatic UTimecodeProvider* TimecodeProvider;"),
        1305: ("f9f53f1eeeeb", ""),                                    # TimecodeFrameRateClassName
        1306: ("659e3faf431d", ""),
        1312: ("71cda99a9334", ""),                                    # DefaultTimecodeFrameRate
        1313: ("1870b37a254b", ""),
        1568: ("6596f74e8552", ""),                                    # PreRenderDelegate
        1569: ("3fc0327c15b6", ""),
        1752: ("12958a47f8b1", "\tstatic TSharedPtr< class IEyeTracker, ESPMode::ThreadSafe > EyeTrackingDevice;"),
        2016: ("440edf01451a", ""),                                    # Set/GetCustomTimeStep
        2019: ("afe9fe51d590", ""),
        2040: ("a752ce406a21", ""),                                    # UpdateTimecode
        2047: ("83e734217cbc", ""),                                    # Set/GetTimecodeProvider
        2050: ("f95eecee1f7b", ""),
        2076: ("583dd3c7e3c9", (2076, "virtual void FNLayout_AfterShouldThrottleCPUUsage1() {} "
                                     "virtual void FNLayout_AfterShouldThrottleCPUUsage2() {}")),
        2598: ("b61b5685a270", ""),                                    # InitializeEyeTrackingDevice
        2790: ("bb4de198c1f4", DEVIRTUALIZE),
        2793: ("aeadfb0317b3", DEVIRTUALIZE),
        3294: ("94e4fe80d3a7", ""),                                    # RenderStatTimecode
    },
    # ANavigationData: ProjectPoint is a virtual of the class itself, after
    # GetRandomPointInNavigableRadius (the reference's slot holds ARecastNavMesh::ProjectPoint:
    # 430 bytes, 6 differing outside relocations); public 4.20 declares it in
    # INavigationDataInterface as well, so the override goes to that interface's vtable. A
    # placeholder takes the slot. CalcPathLength precedes CalcPathCost: the reference's
    # UNavigationSystemV1::GetPathLength calls slot 0x6D8 and GetPathCost 0x6E0.
    "Runtime/NavigationSystem/Public/NavigationData.h": {
        800: ("da39a3ee5e6b", "virtual bool FNLayout_ProjectPoint() const { return false; }"),
        812: ("9c1a6bdbe3a6", (817,)),
        817: ("6e4ebb867ec5", (812,)),
    },
    # UMovieSceneTrack: a virtual returning false after SupportsMultipleRows, overridden by none
    # of the 37 reference track vtables.
    "Runtime/MovieScene/Public/MovieSceneTrack.h": {
        247: ("da39a3ee5e6b", "virtual bool FNLayout_AfterSupportsMultipleRows() const { return false; }"),
    },

    # Interfaces that are not UObjects (ENGINE_DIFFERENCES #20-#23).

    # FMaterial: the reference's FMaterialResource vtable (0x03618798) has 99 slots, ours 103. Its
    # slots read UMaterial's usage bitfields, which identify them: the flag word lacks
    # bWriteOnlyAlpha and bUsedWithGeometryCache, the bEnableResponsiveAA word lacks
    # bContactShadows, and with them the getters ShouldWriteOnlyAlpha, ShouldDoContactShadows and
    # IsUsedWithGeometryCache go (ShouldEnableResponsiveAA follows ShouldDisableDepthTest,
    # GetTessellationMode follows IsUsedWithUI). CompilePropertyAndSetMaterialProperty (or eax,-1)
    # is followed by GatherCustomOutputExpressions: no SetupExtaCompilationSettings.
    "Runtime/Engine/Public/MaterialShared.h": {
        1177: ("787c405e5496", NONVIRTUAL),                        # ShouldWriteOnlyAlpha
        1180: ("243f1d9b417b", DEVIRTUALIZE),                      # ShouldDoContactShadows
        1203: ("8c01899d4ddf", DEVIRTUALIZE),                      # IsUsedWithGeometryCache
        1419: ("27811fa9ec04", DEVIRTUALIZE),                      # SetupExtaCompilationSettings
        1874: ("c20647232f47", DEVIRTUALIZE),                      # FMaterialResource overrides
        1877: ("76577b11040c", DEVIRTUALIZE),
        1899: ("57ebcf7cbe7d", DEVIRTUALIZE),
    },
    "Runtime/Landscape/Private/LandscapeRender.cpp": {
        3510: ("5a1375e101c1", NONVIRTUAL),                        # FLandscapeMaterialResource's
    },
    # FReferenceCollector: one more virtual, a no-op (ret), between
    # MarkWeakObjectReferenceForClearing and HandleObjectReference, in the base vtable
    # (0x034E3F50) and FReplaceObjectRefCollector's (0x034A49E0) alike.
    "Runtime/CoreUObject/Public/UObject/UObjectGlobals.h": {
        1727: ("3a720b4e07eb", (1727, "virtual void FNLayout_AfterMarkWeakObjectReferenceForClearing() {}")),
    },
    # UAnimInstance: no virtual CanRunParallelWork (the reference's slot after SnapshotPose is
    # OnMontageInstanceStopped's tail jump to ClearMontageInstanceReferences) and no virtual
    # GetLODLevel (PreUpdateAnimation, which sets bNeedsUpdate, follows DisplayDebugInstance).
    # GetProxyOnGameThread's CreateAnimInstanceProxy call is at 0x2B8, ours 0x2C8.
    # Its members are 4.19's (ENGINE_DIFFERENCES #42). The reference's FClassParams (0x0389A6E0)
    # lists 15 properties, in reverse declaration order: DeltaTime (0x28, CPF_Deprecated, not
    # editor-only), CurrentSkeleton (0x30), RootMotionMode (0x38), then native bools, not
    # bitfields: bRunUpdatesInWorkerThreads (0x39), bCanUseParallelUpdateAnimation (0x3A),
    # bUseMultiThreadedAnimationUpdate (0x3B), bWarnAboutBlueprintUsage (0x3C), the four
    # delegates (0x40), bQueueMontageEvents (private, 0xE0), NotifyQueue (0x110) and
    # ActiveAnimNotifyState (0x180); no bUsingCopyPoseFromMesh. Every bool record gives
    # SizeOfOuter 0x380. The constructor (0x01DFF370) writes RootMotionMode at 0x38, bNeedsUpdate
    # (a bool) at 0x3D and bUseMultiThreadedAnimationUpdate at 0x3B, and zeroes a word at 0x108,
    # between QueuedMontageEndedEvents (0xF8) and NotifyQueue: the two recursion guards, declared
    # and initialized outside DO_CHECK (nothing else in the image reads them). PreUpdateAnimation
    # (slot 86) sets byte 0x3D; bQueueMontageEvents lies after ActiveMontagesMap (0x90 to 0xE0).
    "Runtime/Engine/Classes/Animation/AnimInstance.h": {
        358: ("da39a3ee5e6b", "\tfloat DeltaTime_DEPRECATED;"),
        367: ("f6b9602dc7ec", ""),                                     # #if WITH_EDITORONLY_DATA
        370: ("d15bcb6cbe03", ""),
        381: ("bdc02e47bae7", "\tbool bRunUpdatesInWorkerThreads_DEPRECATED;"),
        392: ("662fb54369ff", "\tbool bCanUseParallelUpdateAnimation_DEPRECATED;"),
        394: ("da39a3ee5e6b", "\tbool bUseMultiThreadedAnimationUpdate;"),
        401: ("3b30a5b5c3c8", "\tbool bWarnAboutBlueprintUsage_DEPRECATED;"),
        402: ("236b2c747eac", ""),                                     # #endif
        412: ("b6f4b5cc5b94", ""),
        416: ("4e50f042a380", ""),                                     # bUsingCopyPoseFromMesh
        419: ("13d14b39e25d", "\tbool bNeedsUpdate;"),
        425: ("0ec46314eed5", ""),
        429: ("a7f05ff6af2d", ""),
        432: ("19d967cfc7cf", ""),
        485: ("56d21a7ee138", DEVIRTUALIZE),
        721: ("da39a3ee5e6b", "\tbool bQueueMontageEvents;"),
        727: ("da39a3ee5e6b", "\tbool bPostUpdatingAnimation; bool bUpdatingAnimation;"),
        1030: ("68ef0be20605", DEVIRTUALIZE),
    },
    "Runtime/Engine/Private/Animation/AnimInstance.cpp": {
        92: ("addff4e66881", ""),                                      # #if DO_CHECK
        95: ("236b2c747eac", ""),
    },
    # FUniqueNetId has no virtual GetType: IsValid is at 0x18 and ToString at 0x20.
    # FUniqueNetIdWrapper::ToString with those slots is the reference's 0x00327580 (masked bytes).
    "Runtime/CoreUObject/Public/UObject/CoreOnline.h": {
        147: ("633b48938360", DEVIRTUALIZE),
    },

    # Shader platforms and the per-platform uniform buffer cache (ENGINE_DIFFERENCES #25, #26).

    # No Lumin shader platforms: the reference holds neither SF_VULKAN_SM5_LUMIN nor
    # SF_VULKAN_ES31_LUMIN (their neighbours SF_VULKAN_SM5, SF_VULKAN_ES31_ANDROID are there),
    # never the IsVulkanPlatform mask 0x303A0000 (bits 28 and 29) that our objects hold, and its
    # per-platform arrays have 28 entries (below): SP_NumPlatforms is 28.
    "Runtime/RHI/Public/RHIDefinitions.h": {
        64: ("a5c8d81fda4f", ""),                                  # SP_VULKAN_SM5_LUMIN
        65: ("568b8dceca64", ""),                                  # SP_VULKAN_ES3_1_LUMIN
        67: ("88386856d97d", "\tSP_NumPlatforms\t\t\t= 28,"),
        816: ("767f388a6adf", "\t\t|| Platform == SP_VULKAN_ES3_1_ANDROID || Platform == SP_VULKAN_PCES3_1"),
        849: ("5226be3d461f", "\treturn Platform == SP_VULKAN_SM5 || Platform == SP_VULKAN_SM4 || Platform == SP_VULKAN_PCES3_1 || Platform == SP_VULKAN_ES3_1_ANDROID;"),
        854: ("6b6c1a3bc393", "\treturn Platform == SP_VULKAN_SM5;"),
        864: ("0811f09c59ac", "\treturn Platform == SP_VULKAN_PCES3_1 || Platform == SP_VULKAN_ES3_1_ANDROID;"),
        904: ("f12992adc02b", ""),                                 # GetMaxSupportedFeatureLevel
        924: ("438ef68a5dba", ""),
    },
    "Runtime/RHI/Private/RHI.cpp": {
        624: ("e0ba02657e8b", ""),                                 # NAME_VULKAN_ES3_1_LUMIN
        631: ("14588402f55f", ""),                                 # NAME_VULKAN_SM5_LUMIN
        693: ("f12992adc02b", ""),                                 # LegacyShaderPlatformToShaderFormat
        694: ("4113b9007924", ""),
        695: ("438ef68a5dba", ""),
        696: ("429ce6129cf2", ""),
        735: ("56625bd4f4cc", ""),                                 # ShaderFormatToLegacyShaderPlatform
        738: ("eb6692720a73", ""),
    },
    "Runtime/Engine/Private/VolumeTexture.cpp": {
        562: ("f12992adc02b", ""),                                 # ShaderPlatformSupportsCompression
    },
    "Runtime/VulkanRHI/Private/VulkanRHI.cpp": {                   # PLATFORM_LUMIN(GL4) are 0 here
        69: ("90043f569547", "\t\tGMaxRHIShaderPlatform = PLATFORM_ANDROID ? SP_VULKAN_ES3_1_ANDROID : SP_VULKAN_PCES3_1;"),
        79: ("00ebe2179bec", "\t\tGMaxRHIShaderPlatform = SP_VULKAN_SM5;"),
    },

    # The uniform buffer declarations are cached per shader platform, as before 4.20.
    # FCachedUniformBufferDeclaration: the reference's cache maps step 0x1D0 per element (key,
    # 28 TSharedPtr<FString>, hash links), and CacheUniformBufferIncludes (0x015C4830) takes the
    # platform and stores Declaration[Platform] at 8 + Platform * 16.
    # FShaderType (constructor 0x015B8480, 0x148 bytes, ours 0x130): after GlobalListLink (0x98)
    # come ReferencedUniformBufferStructsCache (0xB0), bool[28] bCachedUniformBufferStructDeclarations
    # (0x100, zeroed in the constructor body) and SerializationHistory (0x120).
    # FVertexFactoryType (constructor 0x015B8700, 0x1C8 bytes, ours 0x1B0): bool[28] at 0xB8,
    # SerializationHistory[6] at 0xD8.
    # AddReferencedUniformBufferIncludes (FShaderType 0x015C1880, FVertexFactoryType 0x015C1E20)
    # test and set the flag of the platform, pass it to CacheUniformBufferIncludes and end with
    # the GeneratedUniformBuffers.ush append: the reference has no PLATFORM_SUPPORTS_SRV_UB.
    # CreateUniformBufferShaderDeclaration (0x015C8FD0) takes the platform and calls
    # CreateHLSLUniformBufferDeclaration (0x015C71C0) with a third argument, false for
    # SP_OPENGL_SM4, SP_OPENGL_SM5, SP_OPENGL_ES31_EXT, SP_OPENGL_ES3_1_ANDROID and SP_SWITCH,
    # true otherwise, testing {1, 6, 13} and {24, 25} apart (two if groups; a switch or one ||
    # chain is one bit test and inlines the function). What the generator does with it is not
    # reconstructed (its templates differ
    # from 4.20's: no PLATFORM_SUPPORTS_SRV_UB_MACRO, another PrePadding format); the parameter
    # is accepted and unused.
    "Runtime/ShaderCore/Public/ShaderCore.h": {
        1025: ("9fc5725a8157", "\tTSharedPtr<FString> Declaration[SP_NumPlatforms];"),
    },
    "Runtime/ShaderCore/Public/Shader.h": {
        1042: ("26d9333261ee", "\t\tfor (int32 Platform = 0; Platform < SP_NumPlatforms; Platform++) { bCachedUniformBufferStructDeclarations[Platform] = false; }"),
        1096: ("a53122c469cb", ""),                                # moved after the cache
        1103: ("95805f8d89b1", ""),                                # moved after the cache
        1110: ("dee63d965496", (1110, "bool bCachedUniformBufferStructDeclarations[SP_NumPlatforms];", 1096)),
    },
    "Runtime/ShaderCore/Public/VertexFactory.h": {
        219: ("26d9333261ee", "\t\tfor (int32 Platform = 0; Platform < SP_NumPlatforms; Platform++) { bCachedUniformBufferStructDeclarations[Platform] = false; }"),
        257: ("95805f8d89b1", "\tbool bCachedUniformBufferStructDeclarations[SP_NumPlatforms];"),
    },
    "Runtime/ShaderCore/Public/ShaderParameters.h": {
        160: ("16a3a893b250", "extern SHADERCORE_API void CreateUniformBufferShaderDeclaration(const TCHAR* Name,const FUniformBufferStruct& UniformBufferStruct, EShaderPlatform Platform, FString& OutDeclaration);"),
    },
    "Runtime/ShaderCore/Private/Shader.cpp": {
        156: ("26d9333261ee", "\tfor (int32 Platform = 0; Platform < SP_NumPlatforms; Platform++) { bCachedUniformBufferStructDeclarations[Platform] = false; }"),
    },
    "Runtime/ShaderCore/Private/VertexFactory.cpp": {
        120: ("26d9333261ee", "\tfor (int32 Platform = 0; Platform < SP_NumPlatforms; Platform++) { bCachedUniformBufferStructDeclarations[Platform] = false; }"),
    },
    "Runtime/ShaderCore/Private/ShaderParameters.cpp": {
        91: ("e77a8a41fc3d", "\tCreateUniformBufferShaderDeclaration(ParameterName, Struct, Platform, Declaration);"),
        290: ("b7481f9622e0", "static FString CreateHLSLUniformBufferDeclaration(const TCHAR* Name,const FUniformBufferStruct& UniformBufferStruct, bool bFNPlatformOption)"),
        328: ("e94a4a9019a2", "SHADERCORE_API void CreateUniformBufferShaderDeclaration(const TCHAR* Name,const FUniformBufferStruct& UniformBufferStruct, EShaderPlatform Platform, FString& OutDeclaration)"),
        330: ("18dfa28597b4", "\tif (Platform == SP_OPENGL_SM4 || Platform == SP_OPENGL_SM5 || Platform == SP_OPENGL_ES31_EXT) { OutDeclaration = CreateHLSLUniformBufferDeclaration(Name, UniformBufferStruct, false); } else if (Platform == SP_OPENGL_ES3_1_ANDROID || Platform == SP_SWITCH) { OutDeclaration = CreateHLSLUniformBufferDeclaration(Name, UniformBufferStruct, false); } else { OutDeclaration = CreateHLSLUniformBufferDeclaration(Name, UniformBufferStruct, true); }"),
        333: ("343fe81a2fda", "SHADERCORE_API void CacheUniformBufferIncludes(TMap<const TCHAR*,FCachedUniformBufferDeclaration>& Cache, EShaderPlatform Platform)"),
        338: ("35c519fb48d0", "\t\tcheck(BufferDeclaration.Declaration[Platform].Get() == NULL);"),
        345: ("f8766db2211e", "\t\t\t\tCreateUniformBufferShaderDeclaration(StructIt->GetShaderVariableName(), **StructIt, Platform, *NewDeclaration);"),
        347: ("68cd7eae472b", "\t\t\t\tBufferDeclaration.Declaration[Platform] = MakeShareable(NewDeclaration);"),
        # FShaderType::AddReferencedUniformBufferIncludes
        357: ("53ba54755bc1", "\tif (!bCachedUniformBufferStructDeclarations[Platform])"),
        359: ("af25a7bc118c", "\t\tCacheUniformBufferIncludes(ReferencedUniformBufferStructsCache, Platform);"),
        360: ("0b2a044692bc", "\t\tbCachedUniformBufferStructDeclarations[Platform] = true;"),
        367: ("42dd61c385dd", "\t\tcheck(It.Value().Declaration[Platform].Get() != NULL);"),
        368: ("b301a94bd3c9", "\t\tcheck(!It.Value().Declaration[Platform].Get()->IsEmpty());"),
        372: ("875da62cbe0f", "\t\t\tIt.Value().Declaration[Platform]"),
        387: ("5ccbe762da82", ""),                                 # no PLATFORM_SUPPORTS_SRV_UB
        388: ("b6db450779a1", ""),
        389: ("60ba4b2daa4e", ""),
        390: ("634293dfbf57", ""),
        391: ("c2b7df6201fd", ""),
        # FVertexFactoryType::AddReferencedUniformBufferIncludes
        477: ("53ba54755bc1", "\tif (!bCachedUniformBufferStructDeclarations[Platform])"),
        479: ("af25a7bc118c", "\t\tCacheUniformBufferIncludes(ReferencedUniformBufferStructsCache, Platform);"),
        480: ("0b2a044692bc", "\t\tbCachedUniformBufferStructDeclarations[Platform] = true;"),
        487: ("42dd61c385dd", "\t\tcheck(It.Value().Declaration[Platform].Get() != NULL);"),
        488: ("b301a94bd3c9", "\t\tcheck(!It.Value().Declaration[Platform].Get()->IsEmpty());"),
        492: ("875da62cbe0f", "\t\t\tIt.Value().Declaration[Platform]"),
        507: ("5ccbe762da82", ""),                                 # no PLATFORM_SUPPORTS_SRV_UB
        508: ("b6db450779a1", ""),
        509: ("60ba4b2daa4e", ""),
        510: ("634293dfbf57", ""),
        511: ("c2b7df6201fd", ""),
    },

    # FDynamicRHI (ENGINE_DIFFERENCES #24): the reference's FD3D11DynamicRHI vtable (0x03546020)
    # has 202 slots, ours 217. Aligned by placed functions and by the slot each *_RenderThread
    # wrapper calls, the 15 absent are 4.20 additions: GPU fences, staging buffers, pipeline
    # binary libraries, index-buffer UAVs (and their _RenderThread wrapper), the multi-GPU
    # contexts (WITH_MGPU), timer calibration, and five _RenderThread wrappers. They become
    # non-virtual, with the overrides of the compiled RHIs; D3D11's and D3D12's are in Private
    # headers, mirrored as roots of their own (roots()).
    "Runtime/RHI/Public/DynamicRHI.h": {
        213: ("793627a6fc93", DEVIRTUALIZE),                       # RHICreateGPUFence
        218: ("71452440049d", DEVIRTUALIZE),                       # RHICreateStagingBuffer
        253: ("f28ffc0fcd6c", DEVIRTUALIZE),                       # ...PipelineState(..., PipelineBinary)
        258: ("0efcb4895f87", DEVIRTUALIZE),
        324: ("84a1896952c8", NONVIRTUAL),                         # RHICreateUnorderedAccessView(IndexBuffer)
        888: ("8828765a25e6", DEVIRTUALIZE),                       # the FRHIGPUMask overloads
        889: ("6b153cf320cc", DEVIRTUALIZE),
        890: ("49b0266e2903", DEVIRTUALIZE),
        937: ("0b1d35c45c41", DEVIRTUALIZE),                       # RHICreateShaderLibrary_RenderThread
        938: ("c9571100d5c6", DEVIRTUALIZE),                       # RHICreateTextureReference_RenderThread
        946: ("e52d55c7e7bf", DEVIRTUALIZE),                       # RHICreateUnorderedAccessView_RenderThread(IndexBuffer)
        960: ("6dfd19f195f5", DEVIRTUALIZE),                       # RHILock/UnlockTextureCubeFace_RenderThread
        961: ("6f306ea3c42f", DEVIRTUALIZE),
        970: ("896ac16a797c", DEVIRTUALIZE),                       # RHIReadSurfaceFloatData_RenderThread
        990: ("b22df11a2982", DEVIRTUALIZE),                       # RHICalibrateTimers
    },
    "Runtime/Windows/D3D11RHI/Private/D3D11RHIPrivate.h": {
        379: ("229ba4e30a18", NONVIRTUAL),
        447: ("97e86ff7dfaf", NONVIRTUAL),
        448: ("b8c481d81021", NONVIRTUAL),
        # 4.19's RHI command context (ENGINE_DIFFERENCES #57, #59, #60; see the entries at the end)
        534: ("6cc28d27bb95", "		if (GSupportsDepthBoundsTest)"),            # no cached depth bounds
        541: ("21d4e2f23844", "		if (GSupportsDepthBoundsTest)"),
        568: ("559d0814d8b4", Blank(571)),                               # no stored render pass info
        575: ("7ee9f3cad4a7", NONVIRTUAL),
        736: ("401c2c7ac969", ""),                                       # RequestedOcclusionQueriesInBatch
        737: ("dba4895545bd", ""),                                       # ActualOcclusionQueriesInBatch
    },
    "Runtime/D3D12RHI/Private/D3D12RHIPrivate.h": {
        254: ("229ba4e30a18", NONVIRTUAL),
        324: ("58a8ccc6e1f7", NONVIRTUAL),
        325: ("71289a8d59a4", NONVIRTUAL),
        326: ("f16af2266558", NONVIRTUAL),
        419: ("7ee9f3cad4a7", NONVIRTUAL),
    },
    "Runtime/OpenGLDrv/Public/OpenGLDrv.h": {
        365: ("229ba4e30a18", NONVIRTUAL),
        734: ("ba3fde025fd6", NONVIRTUAL),
        735: ("3b287b381026", NONVIRTUAL),
        767: ("07ebfc4a9478", NONVIRTUAL),
        949: ("f2e61d0c7673", NONVIRTUAL),
    },
    "Runtime/VulkanRHI/Public/VulkanDynamicRHI.h": {
        65: ("229ba4e30a18", NONVIRTUAL),
        222: ("07ebfc4a9478", NONVIRTUAL),
        338: ("7ee9f3cad4a7", NONVIRTUAL),
        # No TotalPresentCount: the reference's destructor (0x019A9530) frees InstanceExtensions,
        # InstanceLayers, Devices and Viewports at 0x20/0x30/0x40/0x58, DrawingViewport at 0x68 and
        # LockBufferCS at 0x90, each 8 before ours, with PixelFormatBlockBytes still at 0x8.
        341: ("236fd3af2a90", ""),                                 # TotalPresentCount
    },
    # The reference's Present (0x019C5F40) ends with the viewport's own ++PresentCount (+0xC0);
    # no code in the module increments a dword of the RHI.
    "Runtime/VulkanRHI/Private/VulkanViewport.cpp": {
        706: ("142f6b07b9cb", ""),                                 # ++TotalPresentCount in Present
    },
    "Runtime/NullDrv/Public/NullRHI.h": {
        199: ("0ad8584e0d8a", NONVIRTUAL),
    },

    # FDeferredCleanupInterface declares FinishCleanup first, and it deletes the object
    # (ENGINE_DIFFERENCES #28): 286 reference vtable slots hold 0x022E6350, `if (this)` a call
    # through the next slot with 1 (the deleting destructor), and nothing calls it directly.
    # FPendingCleanupObjects' destructor (0x01A35500) calls slot 0 of each object, with no null
    # test and no delete. Public 4.20 declares the destructor first and a final, empty,
    # deprecated FinishCleanup after it, and deletes the objects itself.
    "Runtime/RenderCore/Public/RenderingThread.h": {
        625: ("49f9bd3df1c9", "\tvirtual void FinishCleanup() { delete this; }"),
        627: ("a5f05ae38d39", ""),
        628: ("aff6ff539aae", (625,)),
    },
    "Runtime/RenderCore/Private/RenderingThread.cpp": {
        1273: ("7e86befb1e88", "\t\tCleanupArray[ObjectIndex]->FinishCleanup();"),
        1302: ("7e86befb1e88", "\t\tCleanupArray[ObjectIndex]->FinishCleanup();"),
    },

    # FBodyInstance (ENGINE_DIFFERENCES #30), 0x200 bytes where ours is 0x1E0. Measured from the
    # reference's constructor (0x021B1020, which its TCppStructOps' Construct jumps to), its
    # destructor, its property records and FBodyInstance's near misses:
    # - Scale3D, CollisionProfileName and CollisionResponses follow ObjectType (0x0C, 0x18,
    #   0x20); MaskFilter, CollisionEnabled, CurrentSceneState, SleepFamily, DOFMode and the
    #   bitfields follow them (0x50-0x57). The bitfields are 4.20's without bContactModification,
    #   the two bHACK_ bits (the reference holds no "p.EnableDynamicPerBodyFilterHacks", the CVar
    #   that guards them), bInterpolateWhenSubStepping (no property record, no name) and
    #   bPendingCollisionProfileSetup (FBodyInstance::SetObjectType, 0x021CB8B0, clears no bit
    #   when it invalidates the profile): bHasSharedShapes is bit 5 of 0x57
    #   (GetAllShapes_AssumesLocked);
    # - two pointer-sized members the constructor zeroes and the destructor does not free lie
    #   after CharDebugName (0x100, 0x108; placeholders), then VelocitySolverIterationCount (0x110,
    #   its record), OwnerComponent (0x114) and BodySetup (0x11C);
    # - the constructor sets neither bOverrideMaxAngularVelocity nor bHasSharedShapes.
    # What used the absent members goes: the deferred profile setup, contact modification,
    # substep interpolation and the per-body filter hacks.
    "Runtime/Engine/Classes/PhysicsEngine/BodyInstance.h": {
        203: ("a404857801a8", (203, "public:", 360, "private:", 375, 379)),
        243: ("cb23d7788f44", ""),
        330: ("2aa9e5b88be9", ""),
        332: ("6e1cf7f3603d", ""),
        350: ("642d942dcd30", ""),
        351: ("6b63b1e90903", ""),
        354: ("07fb98bb18da", ""),
        360: ("b83641ffd6c5", ""),
        375: ("153f849a2c85", ""),
        379: ("98c2fcdeaf6a", ""),
        395: ("4615284c190b", "\tvoid UpdateInterpolateWhenSubStepping() {}"),
        400: ("b2d7336c78e5", "\tbool ShouldInterpolateWhenSubStepping() const { return true; }"),
        498: ("ea4b2e95ae9f", ""),
        512: ("2b87749de7f2", (512, "void* FNLayout_BodyInstance100; void* FNLayout_BodyInstance108;")),
        516: ("d4fc214a005e", (498, 516)),
        803: ("3754b73ae72b", "\tvoid SetContactModification(bool bNewContactModification) {}"),
        1081: ("4c2cd816095f", "\tvoid ApplyDeferredCollisionProfileName() {}"),
    },
    "Runtime/Engine/Private/PhysicsEngine/BodyInstance.cpp": {
        63: ("47ac523bb4c5", Blank(69)),                              # CVarEnableDynamicPerBodyFilterHacks
        471: ("31c1b3ff4a8c", ""),
        475: ("ab23c71d04fe", ""),
        476: ("3782c8d71290", ""),
        477: ("76a051c88e0d", ""),
        500: ("d48355867746", (500, ", FNLayout_BodyInstance100(nullptr), FNLayout_BodyInstance108(nullptr)")),
        646: ("b6147e27fda3", ""),
        684: ("ba6f2285acc4", Blank(691)),                             # ApplyDeferredCollisionProfileName
        697: ("95d153ae08c3", ""),
        707: ("c188c5157670", "\tif (GetCollisionProfileName() != InCollisionProfileName)"),
        715: ("b6147e27fda3", ""),
        814: ("b6147e27fda3", ""),
        991: ("6875365ac49b", "\t\t\tbool bUseContactModification = false;"),
        1173: ("74ab112308d5", "\t\tif (false)"),
        1197: ("9a654cfde11a", "\t\tif (false)"),
        3779: ("b7bcfc18ff82", Blank(3786)),                           # SetContactModification
        4724: ("44db15465d65", "\tbool bUseContactModification = false;"),
        5001: ("6265d7122f46", Blank(5026)),                           # UpdateInterpolateWhenSubStepping
    },
    # Seven post-process pass inputs, as before 4.20 (ENGINE_DIFFERENCES #31): the reference's
    # operator<<(FArchive&, FPostProcessPassParameters&) (0x01873E70) loops 7 times over the input
    # arrays where ours loops 11, and every post-process shader's members after
    # FPostProcessPassParameters are 0x50 earlier (four inputs of 20 bytes). Inputs 7 to 10 are
    # 4.20's for Diaphragm DOF, of which the reference holds nothing (no DiaphragmDOF shader path,
    # no r.DOF.Gather or r.DOF.Recombine variable); its passes stop using them, to compile.
    "Runtime/Renderer/Public/PostProcessParameters.h": {
        29: ("5cad374c026f", ""), 30: ("cac1d92f4f30", ""), 31: ("9e6c322b1fc1", ""), 32: ("29460e57c84c", ""),
    },
    "Runtime/Renderer/Private/PostProcess/DiaphragmDOFGraph.cpp": {
        715: ("8abc329da225", ""), 716: ("5fd80fd857b3", ""), 717: ("f5a0c7b3bbe2", ""), 724: ("795d54ac17a9", ""),
    },
    "Runtime/Renderer/Private/PostProcess/DiaphragmDOFPasses.cpp": {
        1794: ("ff44d489666e", "\telse if (true)"),
        1800: ("5b1e03473b50", ""),
        1822: ("cc072705f712", "\t\tFIntPoint DOFGatherBufferSize = GetInputDesc(ePId_Input3)->Extent;"),
    },
    # FSceneView's 4.19 head (ENGINE_DIFFERENCES #45). The reference's constructor (0x02252BE0)
    # zeroes seven qwords from 0x10 to 0x40, stores PreShadowTranslation at 0x48, ViewActor (from
    # the options' 0xC0) at 0x58, MaxShadowCascades = 10 at 0x90 and constructs ViewMatrices at
    # 0xA0; ours stores the init options (0x1F0 bytes) at 0x50 and ViewMatrices at 0x280. No
    # FSceneViewInitOptions member: 4.20 keeps one only for UpdateProjectionMatrix, which only
    # Magic Leap's Lumin plugin calls (the reference has no Lumin). The extra qword is a second
    # view uniform buffer after ViewUniformBuffer: FViewInfo::CreateSnapshot (0x0190CF90, which
    # copies 0x26E0 bytes) nulls 0x10 and 0x18 together from its null view buffer, then the four
    # mobile directional light buffers from 0x20; FProjectedShadowInfo::GatherDynamicMeshElements
    # sets the shadow cull frustum at 0x40 and PreShadowTranslation at 0x48. Its name is 4.20's
    # local for the downsampled separate translucency view buffer (inferred).
    "Runtime/Engine/Public/SceneView.h": {
        851: ("da39a3ee5e6b", "\tTUniformBufferRef<FViewUniformShaderParameters> DownsampledTranslucencyViewUniformBuffer;"),
        865: ("23026a17a34d", ""),                                     # SceneViewInitOptions
        1197: ("76a58940b1db", ""),                                    # UpdateProjectionMatrix
    },
    "Runtime/Engine/Private/SceneView.cpp": {
        613: ("62058b3c7a8e", ""),                                     # SceneViewInitOptions = ...
        858: ("a6da4480ebd2", Blank(869)),                             # UpdateProjectionMatrix
        1333: ("95d6f6cf1d0f", ""),                                    # LERP_PP(DepthOfFieldMinFstop)
        1357: ("960d23bd47db", Blank(1360)),                           # the blade count's override
    },
    "Runtime/Renderer/Private/SceneRendering.cpp": {
        1421: ("30e66c41b94f", "\tFMemory::Memcpy(Result->ViewUniformBuffer, NullViewUniformBuffer); "
                               "FMemory::Memcpy(Result->DownsampledTranslucencyViewUniformBuffer, NullViewUniformBuffer);"),
    },
    # FPostProcessSettings and FCameraLensSettings without 4.20's diaphragm DOF settings
    # (ENGINE_DIFFERENCES #46). The reference's FStructParams of FPostProcessSettings (0x045074D0)
    # list 317 properties, ours less DepthOfFieldMinFstop, DepthOfFieldBladeCount and their two
    # override bits, in our order: AutoExposureBias at 0x314 (ours 0x31C) and every later member 8
    # earlier, and the override bits from bOverride_DepthOfFieldSensorWidth (SetBit functions) two
    # lower. Its size is still 0x520 (alignment 16), but its data ends at 0x518, where
    # FFinalPostProcessSettings' members begin. FCameraLensSettings' (0x043DB140) has five floats,
    # 0x14 bytes, no DiaphragmBladeCount; the image holds neither name, nor any r.DOF.Gather or
    # r.DOF.Kernel variable. Diaphragm DOF's bokeh model, which the reference does not have, stops
    # reading them, to compile.
    "Runtime/Engine/Classes/Engine/Scene.h": {
        952: ("3ea57a6bc90b", ""),                                     # bOverride_DepthOfFieldMinFstop
        955: ("2b75f42610d2", ""),                                     # bOverride_DepthOfFieldBladeCount
        1305: ("a3f62ab54deb", ""),                                    # DepthOfFieldMinFstop
        1309: ("1df41a4cc870", ""),                                    # DepthOfFieldBladeCount
    },
    "Runtime/Engine/Private/Scene.cpp": {
        465: ("464b4473ef35", ""),
        466: ("ec6578403a4e", ""),
    },
    "Runtime/Renderer/Private/PostProcess/DiaphragmDOFUtils.cpp": {
        91: ("2192b791f311", "\t\tDiaphragmBladeCount = FPostProcessSettings::kDefaultDepthOfFieldBladeCount;"),
        95: ("df4ada60af2e", "\tfloat MinFstop = 0;"),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/Scene.gen.cpp": {
        653: ("648da7d7ab96", Blank(660)),                             # the four records' declarations
        1107: ("72b39f05e089", Blank(1116)),
        2722: ("d2bfe2a9200c", Blank(2745)),                           # the two members' records
        4047: ("b701fd735b9b", Blank(4072)),                           # the two bits' SetBit and records
        5848: ("c4c43ffa8826", ""), 5849: ("aede7c46a5b6", ""),
        5955: ("336bc0683c85", ""), 5956: ("c905b6b8ddd5", ""),
    },
    # UCineCameraComponent's debug focus plane is editor-only, as before 4.20 (ENGINE_DIFFERENCES
    # #47). The reference's ClassParams (0x036AEEA0) list 14 properties, CurrentFocusDistance at
    # 0x890 and FilmbackPresets at 0x8A0, with no FocusPlaneVisualizationMesh, -Material,
    # DebugFocusPlaneComponent or DebugFocusPlaneMID between them; its constructor (0x01C08FF0)
    # zeroes 0x8A0-0x8E0 for the preset arrays and strings and loads no plane mesh or material (the
    # image holds neither S_1_Unit_Plane nor M_SimpleTranslucent). Its vtable's TickComponent (slot
    # 97) is 0x00A69FE0, a folded tail jump to the parent's, so the tick neither creates, updates
    # nor destroys the plane, and the module has no Create-, Destroy- or UpdateDebugFocusPlane.
    "Runtime/CinematicCamera/Public/CineCameraComponent.h": {
        85: ("d6cdf4511370", ""),                                      # DiaphragmBladeCount
        94: ("073835f29cf1", "\t\t\t;"),                               # its comparison
        # the four plane members, as static declarations without storage: UHT's generated header
        # (not patched) names them in its private-offset accessors
        305: ("a9ace3ac0db9", "\tstatic UStaticMesh* FocusPlaneVisualizationMesh;"),
        309: ("45e1e609d29d", "\tstatic UMaterial* FocusPlaneVisualizationMaterial;"),
        313: ("a925ee2164e7", "\tstatic UStaticMeshComponent* DebugFocusPlaneComponent;"),
        317: ("253c895bea1d", "\tstatic UMaterialInstanceDynamic* DebugFocusPlaneMID;"),
    },
    "Runtime/CinematicCamera/Private/CineCameraComponent.cpp": {
        34: ("c3273eceec67", ""),                                      # its default
        59: ("c246a24a510b", Blank(63)),                               # the plane's mesh and material
        93: ("82151fdc899a", Blank(109)),                              # TickComponent's plane upkeep
        340: ("831008580181", Blank(353)),                             # UpdateDebugFocusPlane
        361: ("aef363cad580", ""), 362: ("a461961ef788", ""),          # UpdateCameraLens's overrides
        376: ("e56ff2ddbbe1", ""), 377: ("d5a63d5b75c8", ""),
        379: ("9ec44211050b", ""), 380: ("41db327accd2", ""),
        414: ("f210f6f8ca79", Blank(454)),                             # Create- and DestroyDebugFocusPlane
    },
    GENERATED + "Build/Win64/UE4/Inc/CinematicCamera/CineCameraComponent.gen.cpp": {
        506: ("27d6c7368c76", Blank(509)),                             # DiaphragmBladeCount's record
        544: ("fa6e480d89e5", Blank(553)),
        598: ("34cef68c27f5", ""),
        1104: ("acae1ba1477d", Blank(1119)),                           # the plane members' records
        1225: ("56da7d3add47", Blank(1253)),
        1321: ("e55c1360d4ca", Blank(1324)),
    },
    # SWidget without 4.20's layout caching (ENGINE_DIFFERENCES #32). The reference's constructor
    # (0x013EC2E0) stores a plain FVector2D DesiredSize at 0x2C (from FVector2D::ZeroVector) and
    # CachedGeometry at 0x34, where ours has the two optional sizes, the prepass scale and four
    # flags, then CachedGeometry at 0x4C; every member after them is 0x20 earlier (0x18, and 8 of
    # EnabledState's alignment). Its CacheDesiredSize (0x013C2940) calls ComputeDesiredSize at
    # slot 0x148 and stores at 0x2C; its vtable (0x034FF3C0) has no ChildLayoutChanged and no
    # ValidatePathToChild between GetWindowZoneOverride and CacheDesiredSize, so every later slot is
    # two lower. Its SlatePrepass (0x01451950) and SlatePrepass() (0x01451A60) test no caching
    # variable, and the image holds no Slate.EnableLayoutCaching. GetDesiredSize is inline (Slate's
    # SMenuAnchor::ComputeDesiredSize reads 0x2C; 0x0142BFD0 is the out-of-line copy, 4 callers),
    # and so is Invalidate, without LayoutChanged (72 sites, SWidget::SetVisibility at 0x01450E90
    # among them). TSlotlessChildren's Add (0x014C9470) assigns the parent without invalidating a
    # prepass, though the reference keeps its flag (FSlateTextLayout's constructor sets it at
    # 0x0150C8E4).
    "Runtime/SlateCore/Public/Widgets/SWidget.h": {
        664: ("7513c3cfd236", ""),                                     # LayoutChanged
        665: ("11f8e5729799", ""),                                     # ChildLayoutChanged
        668: ("89605da8b99d", ""),                                     # InvalidatePrepass
        671: ("c2a4a67f7c40", "\tFVector2D GetDesiredSize() const { return DesiredSize; }"),
        676: ("caf4bb6e8b0d", ""),                                     # ConditionallyDetatchParentWidget
        678: ("9caa69370fbd", ""),                                     # ValidatePathToChild
        697: ("eeed46e57e62", "\t\tDesiredSize = InDesiredSize;"),    # Advanced_SetDesiredSize
        698: ("e3a9ad15d3b2", Blank(714)),
        968: ("a454fa288700", "\tFORCEINLINE void Invalidate(EInvalidateWidget InvalidateReason) { "
              "const bool bWasVolatile = IsVolatileIndirectly() || IsVolatile(); "
              "const bool bVolatilityChanged = EnumHasAnyFlags(InvalidateReason, EInvalidateWidget::Volatility) "
              "? Advanced_InvalidateVolatility() : false; "
              "if (bWasVolatile == false || bVolatilityChanged) { Advanced_ForceInvalidateLayout(); } }"),
        1452: ("a5518c0c0bfd", "\tFVector2D DesiredSize;"),
        1453: ("3ec59fe67b3e", ""), 1455: ("8968b8fce82b", ""), 1458: ("709ea1be321a", ""),
        1460: ("45d9f9f5dafc", ""), 1462: ("fc302eac0f66", ""), 1465: ("84d32c17fbdc", ""),
    },
    "Runtime/SlateCore/Private/Widgets/SWidget.cpp": {
        122: ("eac7c97aaad9", "\t, DesiredSize(FVector2D::ZeroVector)"),
        123: ("5b77d7bf3078", Blank(127)),
        499: ("b1837d42badb", ""), 500: ("60ba4b2daa4e", ""), 502: ("c2b7df6201fd", ""),   # SlatePrepass()
        511: ("e0c32472844b", Blank(520)),
        532: ("495c06253527", "\t\t\tif ( Child->Visibility.Get() != EVisibility::Collapsed )"),
        541: ("fcead4212894", ""), 542: ("60ba4b2daa4e", ""), 545: ("c2b7df6201fd", ""),
        548: ("bcea65add3f0", Blank(554)),                             # InvalidatePrepass
        556: ("c4474f1dfbd4", Blank(604)),                             # GetDesiredSize
        617: ("508f64257651", Blank(620)),                             # AssignParentWidget's invalidation
        623: ("7c83876c7751", Blank(643)),                             # ConditionallyDetatchParentWidget
        647: ("ed73307e7470", Blank(670)),                             # LayoutChanged, ChildLayoutChanged
        912: ("3f36a3c23cd1", Blank(926)),                             # Invalidate
        1010: ("93e5383c1204", Blank(1013)),                           # Paint's prepass
    },
    "Runtime/SlateCore/Private/SlateCoreClasses.cpp": {
        16: ("acd9463adf95", Blank(33)),                               # the two variables
    },
    "Runtime/SlateCore/Public/SlateGlobals.h": {
        55: ("639558cd086d", ""), 56: ("62d5301235d0", ""), 58: ("5f4a717b7020", ""), 59: ("ff6b9cf7d6ba", ""),
    },
    # Parent pointers as the fork has them (ENGINE_DIFFERENCES #33). The reference's
    # AssignParentWidget (0x013F95C0) only stores the pointer (ParentWidgetPtr at 0x270), and its
    # 11 callers detach a widget with an empty pointer: FSlotBase's destructor (0x013EFCE0) and
    # DetachWidget (0x01420AC0), TSlotlessChildren::Empty (0x015269E0) and others, where 4.20 calls
    # ConditionallyDetatchParentWidget. FSlotBase::AfterContentOrOwnerAssigned (0x013F8DB0) has no
    # prepass invalidation. The image holds no Slate.EnableFastWidgetPath, so widget paths are
    # always found by arranging children.
    "Runtime/SlateCore/Private/SlotBase.cpp": {
        26: ("a0020f902aab", "\t\tWidget->AssignParentWidget(nullptr);"),
        47: ("a0020f902aab", "\t\tWidget->AssignParentWidget(nullptr);"),
        54: ("65d91431ab40", Blank(57)),
    },
    "Runtime/SlateCore/Public/Layout/Children.h": {
        137: ("5164af16e0ae", ""), 401: ("5164af16e0ae", ""), 436: ("5164af16e0ae", ""),   # InvalidatePrepass
        424: ("fa387c1825c9", "\t\t\t\tChild->AssignParentWidget(nullptr);"),
        455: ("fa387c1825c9", "\t\t\tChild->AssignParentWidget(nullptr);"),
        468: ("fa387c1825c9", "\t\t\tChild->AssignParentWidget(nullptr);"),
    },
    "Runtime/SlateCore/Private/Application/SlateWindowHelper.cpp": {
        100: ("924329b84c04", Blank(149)),                             # the fast path
    },
    "Runtime/SlateCore/Private/Layout/WidgetPath.cpp": {
        258: ("1afa4cec0798", Blank(322)),                             # the fast path
    },
    "Runtime/Slate/Private/Framework/Application/SlateApplication.cpp": {
        930: ("519989921b76", ""),
    },
    "Runtime/Slate/Public/Widgets/Layout/SWidgetSwitcher.h": {
        136: ("b0357be88ea4", ""),                                     # ValidatePathToChild
    },
    "Runtime/Slate/Private/Widgets/Layout/SWidgetSwitcher.cpp": {
        126: ("fb567c9879b0", Blank(131)),
    },
    "Runtime/Slate/Public/Widgets/Layout/SBox.h": {
        128: ("1a8e83a5147d", ""),                                     # ChildLayoutChanged
    },
    "Runtime/Slate/Private/Widgets/Layout/SBox.cpp": {
        136: ("269c00d6b7b2", Blank(146)),
    },
    "Runtime/Slate/Private/Widgets/Layout/SGridPanel.cpp": {
        58: ("435fbc1ebcfa", Blank(62)),
    },
    "Runtime/Slate/Private/Widgets/Layout/SScaleBox.cpp": {
        171: ("7d24e16a364e", Blank(175)),
    },
    # UWidget's interface is 4.19's. The reference's UWidget vtable (0x03683A18) holds
    # SetIsEnabled and SetVisibility at slots 72 and 73, then RemoveFromParent (0x01BCE120),
    # GetOwningPlayer (0x01BA9870) and SynchronizeProperties (0x01BDF570): neither IsHovered nor
    # GetOwningLocalPlayer is virtual. UWidget's natives (0x036A4710, 38 entries) and function
    # links lack GetOwningLocalPlayer and HasMouseCaptureByUser; IsHovered's record has FUNC_Final
    # (0x54020401), and execIsHovered (0x01BFDBC0) calls UWidget::IsHovered (0x01BB0420)
    # directly. UUserWidget reflects GetOwningLocalPlayer (0x54020409) and SetOwningLocalPlayer
    # (0x04020409) itself, as in 4.19: its natives (0x036A3480, 44 entries) hold both,
    # execGetOwningLocalPlayer (0x01BFD6A0) calls 0x01BA9810 directly, execSetOwningLocalPlayer
    # is at 0x01BFEFA0, and both records' properties have the flags below. UWidget keeps a plain
    # GetOwningLocalPlayer only for 4.20's ListView: its body matches no reference function, so
    # the fork's UWidget most likely has none (4.19's had none).
    "Runtime/UMG/Public/Components/Widget.h": {
        478: ("39f34e6b3485", DEVIRTUALIZE),                           # IsHovered
        651: ("d6223d82b98a", DEVIRTUALIZE),                           # GetOwningLocalPlayer
    },
    "Runtime/UMG/Public/Blueprint/UserWidget.h": {
        296: ("3076177ba3f7", "\tULocalPlayer* GetOwningLocalPlayer() const; "
              "DECLARE_FUNCTION(execGetOwningLocalPlayer) { P_FINISH; P_NATIVE_BEGIN; "
              "*(ULocalPlayer**)Z_Param__Result=P_THIS->GetOwningLocalPlayer(); P_NATIVE_END; }"),
        302: ("e70fa0d8c81c", (302, "DECLARE_FUNCTION(execSetOwningLocalPlayer) { "
              "P_GET_OBJECT(ULocalPlayer,Z_Param_LocalPlayer); P_FINISH; P_NATIVE_BEGIN; "
              "P_THIS->SetOwningLocalPlayer(Z_Param_LocalPlayer); P_NATIVE_END; }")),
    },
    GENERATED + "Build/Win64/UE4/Inc/UMG/Widget.gen.cpp": {
        54: ("dcbac8f05893", ""),
        66: ("a91e065351e2", ""),
        699: ("c97267f72ecc", ""),                                     # natives
        708: ("4dc0e7e465ac", ""),
        951: ("909d0fff6717", Blank(984)),                             # GetOwningLocalPlayer's record
        1289: ("d3252441b855", Blank(1336)),                           # HasMouseCaptureByUser's record
        1476: ("295def993da2", "\tconst UE4CodeGen_Private::FFunctionParams "
               "Z_Construct_UFunction_UWidget_IsHovered_Statics::FuncParams = { "
               "(UObject*(*)())Z_Construct_UClass_UWidget, \"IsHovered\", RF_Public|RF_Transient|RF_MarkAsNative, "
               "nullptr, (EFunctionFlags)0x54020401, sizeof(Widget_eventIsHovered_Parms), "
               "Z_Construct_UFunction_UWidget_IsHovered_Statics::PropPointers, "
               "ARRAY_COUNT(Z_Construct_UFunction_UWidget_IsHovered_Statics::PropPointers), 0, 0, "
               "METADATA_PARAMS(nullptr, 0) };"),
        2336: ("4ae6ede935cd", ""),                                    # function links
        2350: ("c509a6aa9d88", ""),
    },
    GENERATED + "Build/Win64/UE4/Inc/UMG/UserWidget.gen.cpp": {
        41: ("db5c9d2791b4", ("\tUMG_API UFunction* Z_Construct_UFunction_UUserWidget_GetOwningLocalPlayer(); "
             "ENGINE_API UClass* Z_Construct_UClass_ULocalPlayer_NoRegister();", 41)),
        112: ("f7d1489876f2", ("\tUMG_API UFunction* Z_Construct_UFunction_UUserWidget_SetOwningLocalPlayer();", 112)),
        798: ("09bf2d7c2f0d", ("\t\t\t{ \"GetOwningLocalPlayer\", &UUserWidget::execGetOwningLocalPlayer },", 798)),
        823: ("d62d64634175", ("\t\t\t{ \"SetOwningLocalPlayer\", &UUserWidget::execSetOwningLocalPlayer },", 823)),
        1144: ("9d2ded511459", ("\t" + uht_object_function("UUserWidget", "GetOwningLocalPlayer", "ReturnValue",
                                                             "ULocalPlayer", 0x0010000000000580, 0x54020409), 1144)),
        3392: ("e198335e78d2", ("\t" + uht_object_function("UUserWidget", "SetOwningLocalPlayer", "LocalPlayer",
                                                             "ULocalPlayer", 0x0010000000000080, 0x04020409), 3392)),
        3897: ("8b85b8e07f21", ("\t\t{ &Z_Construct_UFunction_UUserWidget_GetOwningLocalPlayer, \"GetOwningLocalPlayer\" },", 3897)),
        3954: ("408ca6360807", ("\t\t{ &Z_Construct_UFunction_UUserWidget_SetOwningLocalPlayer, \"SetOwningLocalPlayer\" },", 3954)),
    },
    # The reference links the PhysX SDK of January 2018 (its PhysX3_x64.dll, 3.4.0.0, built
    # 0x5A6268E7; 4.20's is of June 2018). That SDK's PxScene has no asynchronous scene-query
    # update: its abstract PxScene vtable has 113 slots (4.20's DLL: 118) and NpScene's 116
    # (121). Aligned slot by slot the two agree except for 4.20's five consecutive slots
    # setSceneQueryUpdateMode, getSceneQueryUpdateMode (a store and load of one field),
    # sceneQueriesUpdate(task, bool), checkQueries and fetchQueries(bool block). The engine's
    # calls after them are five slots lower in the reference: lockRead to unlockWrite at
    # 0x320-0x338 (ours 0x348-0x360), raycast, sweep and overlap at 0x2C8-0x2D8. PxSceneDesc
    # has no sceneQueryUpdateMode either: the reference's out-of-line constructor (0x021D78E0)
    # stores dynamicTreeRebuildRateHint as a dword at 0xA8 and nothing at 0xAC (ours stores a
    # qword: the member sits in what is padding otherwise). FPhysSubstepTask::
    # SubstepSimulationEnd (0x022253B0) is 4.19's: it fetches the results without a scene lock
    # or update-mode switches. Its class has no SubstepCallbackGuard (an empty guard in
    # shipping): it reads CurrentSubStep at 0xC4, CompletionEvent at 0xC8 and PAScene at 0xE0,
    # ours at 0xC4, 0xD0 and 0xE8.
    "ThirdParty/PhysX3/PhysX_3.4/Include/PxScene.h": {
        1420: ("135b63778f96", ""),                                    # setSceneQueryUpdateMode
        1429: ("ff95c4f81b10", ""),                                    # getSceneQueryUpdateMode
        1448: ("4edd9d56f8b9", ""),                                    # sceneQueriesUpdate
        1461: ("8521bbc3f568", ""),                                    # checkQueries
        1472: ("2251997a4895", ""),                                    # fetchQueries
    },
    "ThirdParty/PhysX3/PhysX_3.4/Include/PxSceneDesc.h": {
        740: ("40b9e7dd4b26", ""),                                     # sceneQueryUpdateMode
        960: ("026517eca25d", ""),                                     # its initializer
    },
    "Runtime/Engine/Private/PhysicsEngine/PhysSubstepTasks.h": {
        216: ("bf3a4151b918", ""),                                     # SubstepCallbackGuard
    },
    "Runtime/Engine/Private/PhysicsEngine/PhysSubstepTasks.cpp": {
        41: ("bda19ad57274", ""),                                      # its initializer
        455: ("60ba4b2daa4e", "\t\t\tPAScene->fetchResults(true, &OutErrorCode);"),
        456: ("971df421f51c", Blank(471)),
    },
    # The same SDK's NvCloth (its NvCloth_x64.dll, linked 0x5A626929) has no teleportToLocation
    # or ignoreVelocityDiscontinuity: its Cloth vtables have 110 slots where 4.20's have 112, the
    # first 18 agree, and 4.20's slots 18 and 19 (a store of a translation and rotation, a store
    # of one flag byte) follow teleport. The engine's later calls are two slots lower. The
    # clothing simulation is 4.19's: FClothingSimulationNv::Simulate (0x0251E830, slot 7 of the
    # vtable at 0x039D6E98) sets the translation and rotation (0x60, 0x68), then gravity (0x98),
    # then calls clearInertia (0x80) when the teleport mode is not None, and does not cache a
    # velocity or root transform after UpdateAnimDrive. FClothingActorNv has no LastVelocity or
    # LastRootTransform: its members from CurrentLodIndex on are 0x40 earlier in the reference
    # (UpdateMotionConstraints reads 0x20, ours 0x60) and it is 0x178 bytes, ours 0x1C0.
    "ThirdParty/PhysX3/NvCloth/include/NvCloth/Cloth.h": {
        182: ("ce2a9dbec181", ""),                                     # teleportToLocation
        194: ("fc27401a2b4d", ""),                                     # ignoreVelocityDiscontinuity
    },
    "Runtime/ClothingSystemRuntime/Public/ClothingSimulationNv.h": {
        100: ("35d0d65790b7", ""),                                     # LastVelocity
        101: ("143464457c3b", ""),                                     # LastRootTransform
    },
    "Runtime/ClothingSystemRuntime/Private/ClothingSimulationNv.cpp": {
        559: ("c5008b705c0c", Blank(565)),                             # 4.20's teleport
        578: ("da39a3ee5e6b", "\t\tif(bTeleport) { CurrentCloth->clearInertia(); }"),
        656: ("c8021b46bc40", Blank(659)),                             # the velocity cache
        1499: ("3322a0d937f0", ""),
        1500: ("2fb9c37950cf", ""),
    },
    # Navigation agents before the NavigationSystem split. FNavAgentProperties::PreferredNavData
    # is 4.19's TSubclassOf<ANavigationData> (the line 4.20 left commented out), not an
    # FSoftClassPath: the reference's record (0x044CBF28) is a class property (type 0x11,
    # flags 0x0014000000000005) at 0x18 whose metaclass function is ANavigationData's
    # (0x0248B450), and NavAgentProps is followed by FixedPathBrakingDistance 0x20 bytes later
    # (0x138, 0x158). FNavDataConfig's members are all 0x10 lower (Color 0x28, NavigationDataClass
    # 0x38). UNavMovementComponent's MovementState (0x160) follows the bitfield directly, and the
    # path follower is a weak pointer after it: StopActiveMovement (0x01F23AC0) tests
    # FWeakObjectPtr::IsValid on +0x164 and calls the object's AbortMove, and UPawnMovementComponent's
    # PawnOwner is at 0x170 (ours 0x180). The reference reflects no PathFollowingComp. Engine
    # cannot see ANavigationData's StaticClass since the split, so IsNavDataMatching compares the
    # stored classes directly (a compile shim; the reference checks each against ANavigationData).
    "Runtime/Engine/Classes/AI/Navigation/NavigationTypes.h": {
        473: ("9debfe825a58", "\tTSubclassOf<ANavigationData> PreferredNavData;"),
        511: ("56982914d6c4", "\t\tPreferredNavData = NavDataClass.Get();"),
    },
    "Runtime/Engine/Private/AI/Navigation/NavigationTypes.cpp": {
        248: ("d8b9c09801a6", "\tUClass* const A = *(UClass* const*)&PreferredNavData; UClass* const B = "
                              "*(UClass* const*)&Other.PreferredNavData; return (A == B || A == nullptr || B == nullptr);"),
    },
    "Runtime/Engine/Classes/GameFramework/NavMovementComponent.h": {
        56: ("642d942dcd30", ""),                                      # UPROPERTY()
        57: ("f39ff4caa832", ""),                                      # UObject* PathFollowingComp;
        63: ("da39a3ee5e6b", "private: TWeakObjectPtr<UObject> PathFollowingComp; public:"),
        104: ("787e1ef094e4", "\tIPathFollowingAgentInterface* GetPathFollowingAgent() { "
                              "return Cast<IPathFollowingAgentInterface>(PathFollowingComp.Get()); }"),
        105: ("769285648731", "\tconst IPathFollowingAgentInterface* GetPathFollowingAgent() const { "
                              "return Cast<const IPathFollowingAgentInterface>(PathFollowingComp.Get()); }"),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/NavMovementComponent.gen.cpp": {
        304: ("f43c0180fac5", ""),                                     # PathFollowingComp's record
        306: ("16a83e027bdc", ""),
        362: ("720f3adf7756", Blank(365)),
        367: ("c438e26f0cea", ""),
        426: ("b4bc0bef1722", ""),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/NavigationTypes.gen.cpp": {
        26: ("844ca10c4e86", (26, "UClass* Z_Construct_UClass_ANavigationData_NoRegister();")),
        434: ("18d760b2f90e", "\t\tstatic const UE4CodeGen_Private::FClassPropertyParams NewProp_PreferredNavData;"),
        473: ("c7dbad638b5a", "\tconst UE4CodeGen_Private::FClassPropertyParams "
                             "Z_Construct_UScriptStruct_FNavAgentProperties_Statics::NewProp_PreferredNavData = { "
                             "UE4CodeGen_Private::EPropertyClass::Class, \"PreferredNavData\", "
                             "RF_Public|RF_Transient|RF_MarkAsNative, (EPropertyFlags)0x0014000000000005, 1, nullptr, "
                             "STRUCT_OFFSET(FNavAgentProperties, PreferredNavData), "
                             "Z_Construct_UClass_ANavigationData_NoRegister, Z_Construct_UClass_UClass, "
                             "METADATA_PARAMS(nullptr, 0) };"),
    },
    # The controllers are 4.19's. AController has no OnNewPawn: its records put TransformComponent
    # at 0x360 and ControlRotation at 0x368 (ours 0x360, 0x3E0: the delegate is 0x78 bytes), and
    # Possess (0x01F6DC50, slot 207 of the vtable at 0x0377AC28) ends after Pawn->Restart()
    # without broadcasting it. 4.20's GetOnNewPawnNotifier returns a copy, so registering on it
    # never reached the controller; it returns an empty delegate here. APlayerController has one
    # latent force feedback map, a TMap (0x50 bytes) where 4.20 has the handle-based
    # DynamicForceFeedbacks and LatentDynamicForceFeedbacks (TSortedMaps, 0x10 each): the latent
    # action's UpdateOperation (0x02227200) adds and removes LatentUUID in the hash map at
    # PC+0x448, ProcessForceFeedbackAndHaptics (0x0221D550) iterates it right after the
    # ActiveForceFeedbackEffects loop, and the records of every later member are 0x30 higher than
    # 4.20's less the controller's 0x78 (NetPlayerIndex 0x4EC, ours 0x534). Controller.h's two
    # lines are in its entry above, with ENGINE_DIFFERENCES #16.
    # APlayerController has no SetDisableHaptics and no bDisableHaptics (ENGINE_DIFFERENCES #51):
    # in the vtable at 0x0382F458 our slot 355 (SafeRetryClientRestart, 0x0221F9A0) is slot 354
    # and every later slot one lower, the image holds no "SetDisableHaptics" (UHT's name), and
    # SetHapticsByValue (0x022228A0) returns on input.DisableHaptics alone. The declaration stays,
    # non-virtual, for the generated header's exec thunk, which nothing references once the
    # natives entry is gone.
    "Runtime/Engine/Private/Controller.cpp": {
        311: ("18b80a948646", Blank(314)),                             # OnNewPawn.Broadcast
    },
    "Runtime/Engine/Classes/GameFramework/PlayerController.h": {
        369: ("d7fce565491d", ""),                                     # DynamicForceFeedbacks
        372: ("4974b1ae3a2e", "\tTMap<int32, FDynamicForceFeedbackDetails*> LatentDynamicForceFeedbacks;"),
        1085: ("2cbb9c54d680", ""),                                    # the handle-based PlayDynamicForceFeedback
        1121: ("95479a4c0b5d", NONVIRTUAL),                            # SetDisableHaptics
        1898: ("324b4fa9a26f", ""),                                    # bDisableHaptics
    },
    "Runtime/Engine/Private/PlayerController.cpp": {
        121: ("93c9b9529d63", ""),                                     # bDisableHaptics = false
        3862: ("ee1daaececa8", Blank(3918)),
        3949: ("f85ffa9a1213", Blank(3959)),                           # SetDisableHaptics
        3965: ("fee2aabbc5ec", "\tbool bAreHapticsDisabled = (CVarDisableHaptics.GetValueOnGameThread() > 0);"),
        4061: ("e99d1c2c2aa7", Blank(4067)),                           # the handle-based actions' update
        4140: ("968ba43232e8", "\t\t\t\tconst bool bAreHapticsDisabled = (CVarDisableHaptics.GetValueOnGameThread() > 0);"),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/PlayerController.gen.cpp": {
        174: ("8148a1274d1f", ""),                                     # SetDisableHaptics' record
        1121: ("2f3dc01b26b6", ""),                                    # natives
        5441: ("ec41d98f4321", Blank(5479)),
        6356: ("e72e25aabccd", ""),                                    # function links
    },
    # Skinned and skeletal mesh components are 4.19's. USkinnedMeshComponent has no socket
    # overrides: its records agree to MasterPoseComponent (0x690), and from PhysicsAssetOverride
    # (ours 0x788, the reference 0x738) everything is 0x50 lower, the size of 4.20's
    # TMap<FName, FName> SocketOverrideLookup; GetSocketBoneName (0x01F3E280) and GetSocketByName
    # (0x01F3E330) call FindSocket(InSocketName) directly, and the image holds neither of 4.20's
    # override warnings. USkeletalMeshComponent has neither the six cloth stiffness floats nor the
    # five cloth bools after ClothBlendWeight (none is reflected; BodySetup follows ClothBlendWeight
    # at 0x910, ours 0x980), nor ClothCollisionSources (ParallelClothTask follows ClothingInteractor
    # at 0xAA8, ours 0xB28), and UpdateClothTransformImp (0x0228FB50) copies no collision sources.
    # Their vtables (ENGINE_DIFFERENCES #56) have no UpdateVisualizeLODString (USkeletalMeshComponent's
    # at 0x037723B8: our FinalizeBoneTransform, slot 277, is slot 276; its only caller is
    # non-shipping) and no virtual K2_SetAnimInstanceClass (our SkelMeshCompOnParticleSystemFinished,
    # slot 292, is slot 290). The image names the UFunction SetAnimInstanceClass, 4.19's; the
    # 4.20 name of the generated code stays.
    "Runtime/Engine/Classes/Components/SkinnedMeshComponent.h": {
        255: ("777c9c99c5d3", ""),                                     # SocketOverrideLookup
        816: ("daf83d7428ad", ""),                                     # UpdateVisualizeLODString
        961: ("ea167b23dc2a", ""),                                     # the override API
        962: ("6a383961b4fb", ""),
        963: ("46fbfc8fd689", ""),
    },
    "Runtime/Engine/Private/Components/SkinnedMeshComponent.cpp": {
        1655: ("f66fac59dcb2", ""),                                    # GetSocketByName
        1656: ("bdcd1036f655", ""),
        1662: ("ddb53a2d81f6", "\t\tSocket = SkeletalMesh->FindSocket(InSocketName);"),
        1666: ("a04aa53f5de1", "\t\tUE_LOG(LogSkinnedMeshComp, Warning, TEXT(\"GetSocketByName(%s): No SkeletalMesh for "
                               "Component(%s) Actor(%s)\"), *InSocketName.ToString(), *GetName(), *GetNameSafe(GetOuter()));"),
        1667: ("5061ed956850", Blank(1675)),
        1681: ("a236148fa860", Blank(1706)),                           # Add/RemoveSocketOverride(s)
        1720: ("f66fac59dcb2", ""),                                    # GetSocketBoneName
        1721: ("bdcd1036f655", ""),
        1724: ("23ddc58498a7", "\tUSkeletalMeshSocket const* TmpSocket = SkeletalMesh->FindSocket(InSocketName);"),
        1731: ("ee30f1159d6f", "\tif( GetBoneIndex(InSocketName) != INDEX_NONE )"),
        1733: ("ecee6029b8ac", "\t\treturn InSocketName;"),
    },
    "Runtime/Engine/Classes/Components/SkeletalMeshComponent.h": {
        559: ("5fd61f671e41", Blank(590)),                             # the stiffness floats and cloth bools
        656: ("22ae0884ac2e", NONVIRTUAL),                             # K2_SetAnimInstanceClass
        1127: ("6e04b929d09d", ""),                                    # ClothCollisionSources
        1453: ("e1b79eef4c26", ""),                                    # UpdateVisualizeLODString
        1769: ("178364a7a945", ""),                                    # and its functions
        1772: ("62849ee81629", ""),
        1775: ("7d57ae99b54a", ""),
        1779: ("8b20b23de466", ""),
        1796: ("cc2207347823", ""),
        1797: ("118507de1e4b", ""),
        1798: ("2fd4e43e70ce", ""),
        1812: ("a85746cb2ed8", ""),
    },
    "Runtime/Engine/Private/Components/SkeletalMeshComponent.cpp": {
        197: ("2098d1272479", Blank(207)),                             # their initializers
        1034: ("948e2d29cfb8", Blank(1052)),                           # UpdateVisualizeLODString
    },
    "Runtime/Engine/Private/SkeletalMeshComponentPhysics.cpp": {
        2389: ("2cbb15276044", Blank(2460)),                           # ExtractCollisionsForCloth
        2497: ("39c2e4d86052", Blank(2513)),                           # CopyClothCollisionSources
        2761: ("3156a74ad203", Blank(2802)),                           # Add/RemoveClothCollisionSource
        2859: ("1fa53f7a1cf4", Blank(2862)),                           # UpdateClothTransformImp's copy
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/SkeletalMeshComponent.gen.cpp": {
        3608: ("f09a75dc101b", Blank(3656)),                           # the eleven cloth records
        4101: ("5b7bf1d50308", Blank(4197)),
        4690: ("a16277a11c2f", Blank(4700)),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/BodyInstance.gen.cpp": {
        243: ("b5a0926afffc", Blank(247)),                             # bInterpolateWhenSubStepping's record
        549: ("61019771839b", Blank(559)),
        883: ("a4ecf305a195", ""),
    },
    # UEngine's 4.19 members (Engine.h's entry above): the code of the members it lacks. The
    # functions that exist only for them go (Set/GetCustomTimeStep, Set/GetTimecodeProvider,
    # UpdateTimecode, InitializeTimecodeProvider/CustomTimeStep, InitializeEyeTrackingDevice and
    # RenderStatTimecode with its STAT_Timecode registration); Init, PreExit,
    # UpdateTimeAndHandleMaxTickRate, InitializeObjectReferences, RenderStatFPS and UGameEngine's
    # constructor lose their uses (the image has none of RenderStatFPS's "%s : Synchronized"
    # strings), and so do the four renderers' PreRender broadcasts. UNavigationSystemConfig, which
    # read NavigationSystemConfigClassName, is not in the reference (its name is not in the
    # image); its default class stays empty.
    "Runtime/Engine/Private/UnrealEngine.cpp": {
        1278: ("4d460d03e629", ""),                                    # InitializeEyeTrackingDevice();
        1474: ("d5952fc4f9b2", ""),                                    # STAT_Timecode
        1573: ("d12678d7cd6a", ""),                                    # PreExit's SetTimecodeProvider(nullptr)
        1574: ("32c0a79b2c74", ""),                                    # and SetCustomTimeStep(nullptr)
        1710: ("1080b121d785", Blank(1718)),                           # the CustomTimeStep update
        1920: ("699fb812260f", ""),                                    # UpdateTimecode();
        1923: ("e35f64dfd316", Blank(1992)),                           # Set*, UpdateTimecode
        2097: ("9dc2d3ec2e22", Blank(2135)),                           # Initialize{TimecodeProvider,CustomTimeStep}
        2321: ("e5de86d16fc5", ""),
        2322: ("3efd437fa99d", ""),
        2899: ("345d3f2a972c", Blank(2991)),                           # InitializeEyeTrackingDevice
        13965: ("d55e719eb6a9", Blank(13989)),                         # RenderStatFPS's CustomTimeStep state
        15711: ("9e9ff4685e85", Blank(15749)),                         # RenderStatTimecode
    },
    "Runtime/Engine/Private/GameEngine.cpp": {
        698: ("a0eec35f7096", ""),                                     # DefaultTimecodeFrameRate
    },
    "Runtime/Engine/Private/AI/NavigationSystemConfig.cpp": {
        21: ("38d05d86a776", Blank(25)),
    },
    "Runtime/Renderer/Private/PostProcess/PostProcessVisualizeComplexity.cpp": {
        30: ("b1447f545edb", Blank(32)),                               # the ES3_1 count
    },
    "Runtime/Renderer/Private/DeferredShadingRenderer.cpp": {
        725: ("424723eda9c6", ""),                                     # GetPreRenderDelegate().Broadcast()
        761: ("424723eda9c6", ""),
    },
    "Runtime/Renderer/Private/MobileShadingRenderer.cpp": {
        196: ("424723eda9c6", ""),
    },
    "Runtime/Renderer/Private/SceneHitProxyRendering.cpp": {
        461: ("424723eda9c6", ""),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/Engine.gen.cpp": {
        1972: ("c400365fba16", Blank(1991)),                           # the seven records
        2182: ("e9156078dc50", Blank(2185)),
        2561: ("9207c52a4709", Blank(2564)),
        3135: ("514bdf8bd214", Blank(3176)),
        3539: ("29e0bb7aa40c", Blank(3544)),
        4206: ("56e7c304287e", Blank(4213)),
        4463: ("e75d52ceea89", ""),
        4464: ("33e94f23bcb1", ""),
        4465: ("16a7c30085e7", ""),
        4466: ("d7d282bc99b0", ""),
        4467: ("6513c8f09e1a", ""),
        4519: ("6de15b15452c", ""),
        4622: ("889919d74414", ""),
    },
    # IDynamicResolutionState has no IsSupported: FDefaultDynamicResolutionState's vtable
    # (0x0379FBE8) has 8 slots, the destructor, ResetHistory (enqueues on the proxy),
    # SetupMainViewFamily (tests bIsEnabled at +0x10), the two fraction getters, SetEnabled,
    # IsEnabled and ProcessEvent, and UEngine::EmitDynamicResolutionEvent calls the last three at
    # 0x28, 0x30 and 0x38 (ours 0x30, 0x38 and 0x40).
    "Runtime/Engine/Public/DynamicResolutionState.h": {
        43: ("86a07f651dc3", NONVIRTUAL),
    },
    "Runtime/Engine/Private/DynamicResolution.cpp": {
        789: ("0dc7561b4370", NONVIRTUAL),
    },
    # 4.20's IInterface_PreviewMeshProvider is not in the reference (no Interface_PreviewMeshProvider
    # name), and no class implements INodeMappingProviderInterface. The reference's own UHT class
    # records (exact Z_Construct_UClass_* functions, their FClassParams) list the interfaces:
    # UPhysicsAsset, UAnimBlueprint and URig none, UAnimationAsset and USkeleton
    # IInterface_AssetUserData at 0x28, USkeletalMesh the collision provider at 0x28 and
    # IInterface_AssetUserData at 0x30. USkeletalMesh's constructor stores two secondary vtables
    # (0x03857CD8 and 0x03857D08, six slots each). Every reflected member of the seven classes is
    # 8 lower than ours. The overrides become plain functions (their shipping bodies are trivial;
    # only editor code calls them through the interfaces). A class left with no interface would get
    # UHT's `_getUObject() const override` from its generated header: its INCLASS macro is
    # redefined without it, on blank lines between that header's include and the class.
    "Runtime/Engine/Classes/Animation/AnimationAsset.h": {
        765: ("a77b7dc7814f", "class UAnimationAsset : public UObject, public IInterface_AssetUserData"),
        861: ("c32715642a16", DEVIRTUALIZE),                       # SetPreviewMesh
        862: ("23c857753aaa", DEVIRTUALIZE),                       # GetPreviewMesh(bool)
        863: ("9fe474ed3f2a", DEVIRTUALIZE),                       # GetPreviewMesh() const
    },
    "Runtime/Engine/Classes/Animation/Skeleton.h": {
        275: ("7fe7eb6cddf2", "class USkeleton : public UObject, public IInterface_AssetUserData"),
        538: ("23c857753aaa", DEVIRTUALIZE),
        539: ("9fe474ed3f2a", DEVIRTUALIZE),
        540: ("5daa9c8089a5", DEVIRTUALIZE),
    },
    "Runtime/Engine/Classes/PhysicsEngine/PhysicsAsset.h": {
        14: ("da39a3ee5e6b", "#undef Engine_Source_Runtime_Engine_Classes_PhysicsEngine_PhysicsAsset_h_31_INCLASS"),
        17: ("da39a3ee5e6b", "#define Engine_Source_Runtime_Engine_Classes_PhysicsEngine_PhysicsAsset_h_31_INCLASS "
             "private: static void StaticRegisterNativesUPhysicsAsset(); "
             "friend struct Z_Construct_UClass_UPhysicsAsset_Statics; public: "
             "DECLARE_CLASS(UPhysicsAsset, UObject, COMPILED_IN_FLAGS(0), CASTCLASS_None, "
             "TEXT(\"/Script/Engine\"), ENGINE_API) DECLARE_SERIALIZER(UPhysicsAsset) "
             "Engine_Source_Runtime_Engine_Classes_PhysicsEngine_PhysicsAsset_h_31_ARCHIVESERIALIZER"),
        29: ("5d4f8766821d", "class UPhysicsAsset : public UObject"),
        197: ("3ab0d3cb548c", DEVIRTUALIZE),
        198: ("cab4a96910f1", DEVIRTUALIZE),
    },
    "Runtime/Engine/Classes/Animation/AnimBlueprint.h": {
        11: ("da39a3ee5e6b", "#undef Engine_Source_Runtime_Engine_Classes_Animation_AnimBlueprint_h_66_INCLASS"),
        15: ("da39a3ee5e6b", "#define Engine_Source_Runtime_Engine_Classes_Animation_AnimBlueprint_h_66_INCLASS "
             "private: static void StaticRegisterNativesUAnimBlueprint(); "
             "friend struct Z_Construct_UClass_UAnimBlueprint_Statics; public: "
             "DECLARE_CLASS(UAnimBlueprint, UBlueprint, COMPILED_IN_FLAGS(0 | CLASS_Config), CASTCLASS_None, "
             "TEXT(\"/Script/Engine\"), NO_API) DECLARE_SERIALIZER(UAnimBlueprint) "
             "Engine_Source_Runtime_Engine_Classes_Animation_AnimBlueprint_h_66_ARCHIVESERIALIZER"),
        64: ("ca4004844583", "class ENGINE_API UAnimBlueprint : public UBlueprint"),
        158: ("c32715642a16", DEVIRTUALIZE),
        159: ("23c857753aaa", DEVIRTUALIZE),
        160: ("9fe474ed3f2a", DEVIRTUALIZE),
    },
    "Runtime/Engine/Classes/Engine/SkeletalMesh.h": {
        383: ("8ec863f34f81", "class ENGINE_API USkeletalMesh : public UObject, "
              "public IInterface_CollisionDataProvider, public IInterface_AssetUserData"),
        1047: ("e7ba11582ba1", DEVIRTUALIZE),                      # GetMappableNodeData
    },
    "Runtime/Engine/Classes/Animation/Rig.h": {
        20: ("da39a3ee5e6b", "#undef Engine_Source_Runtime_Engine_Classes_Animation_Rig_h_148_INCLASS"),
        23: ("da39a3ee5e6b", "#define Engine_Source_Runtime_Engine_Classes_Animation_Rig_h_148_INCLASS "
             "private: static void StaticRegisterNativesURig(); "
             "friend struct Z_Construct_UClass_URig_Statics; public: "
             "DECLARE_CLASS(URig, UObject, COMPILED_IN_FLAGS(0), CASTCLASS_None, "
             "TEXT(\"/Script/Engine\"), ENGINE_API) DECLARE_SERIALIZER(URig) "
             "Engine_Source_Runtime_Engine_Classes_Animation_Rig_h_148_ARCHIVESERIALIZER"),
        146: ("662f70384993", "class URig : public UObject"),
        220: ("38001e8a4609", DEVIRTUALIZE),                       # GetMappableNodeData
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/AnimationAsset.gen.cpp": {
        933: ("54e997d8f76d", ""),                                     # the preview-mesh interface
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/Skeleton.gen.cpp": {
        1119: ("46e1162e316c", ""),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/SkeletalMesh.gen.cpp": {
        2321: ("69b02b35b1a4", ""),                                    # the node-mapping interface
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/PhysicsAsset.gen.cpp": {
        210: ("3632424c7ef7", ""),
        383: ("d8857f0be223", Blank(385)),
        397: ("fa72fa7e7b16", "\t\tnullptr, 0,"),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/AnimBlueprint.gen.cpp": {
        258: ("3632424c7ef7", ""),
        353: ("8adfdf3c2865", Blank(355)),
        367: ("fa72fa7e7b16", "\t\tnullptr, 0,"),
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/Rig.gen.cpp": {
        566: ("3632424c7ef7", ""),
        607: ("e59658f1c0bf", Blank(609)),
        621: ("fa72fa7e7b16", "\t\tnullptr, 0,"),
    },
    # FReferenceSkeleton has no bOnlyOneRootAllowed (4.20, for ControlRig) or the constructor that
    # sets it: USkeleton's VirtualBoneGuid and later records and USkeletalMesh's ClothingAssets and
    # later are 8 lower again, after ReferenceSkeleton and RefSkeleton. The two checks it guarded
    # compile to nothing in shipping.
    "Runtime/Engine/Public/ReferenceSkeleton.h": {
        99: ("bf55aa86faa8", ""),
        100: ("573159baae9b", ""),
        101: ("bf21a9e8fbc5", ""),
        130: ("10302a3076e8", ""),
        171: ("438cf9016e5c", "\t\tcheckSlow("),
        201: ("305ae31190a6", "\t\tcheck("),
    },
    # UHT's records of UAnimInstance as the reference's (AnimInstance.h above): DeltaTime and the
    # three deprecated bools are not editor-only, the bools are native, bUsingCopyPoseFromMesh has
    # none, and the definitions follow the reference's order (bQueueMontageEvents after NotifyQueue,
    # bUseMultiThreadedAnimationUpdate after bWarnAboutBlueprintUsage, DeltaTime last).
    GENERATED + "Build/Win64/UE4/Inc/Engine/AnimInstance.gen.cpp": {
        3489: ("4f054aeaf662", ""),
        3490: ("b68943f81828", ""),
        3496: ("f6b9602dc7ec", ""),                                    # #if WITH_EDITORONLY_DATA
        3516: ("fb17e405c8cb", ""),
        3626: ("0ae883f8efff", (3626, uht_native_bool("UAnimInstance", "bQueueMontageEvents",
                                                       "bQueueMontageEvents", 0x0040000000002000))),
        3670: ("a6233a04eb79", Blank(3674)),
        3682: ("85ef0e6f5454", Blank(3686)),                           # bUsingCopyPoseFromMesh
        3694: ("f3123026245f", Blank(3698)),
        3699: ("f6b9602dc7ec", ""),
        3705: ("ef63c5f17804", Blank(3708)),
        3709: ("0504d0301797", "\t" + uht_native_bool("UAnimInstance", "bWarnAboutBlueprintUsage",
                                                      "bWarnAboutBlueprintUsage_DEPRECATED", 0x0010000020000000)
               + " " + uht_native_bool("UAnimInstance", "bUseMultiThreadedAnimationUpdate",
                                       "bUseMultiThreadedAnimationUpdate", 0x0010000000000000)),
        3715: ("a03ff3e240a8", Blank(3718)),
        3719: ("8affcf1b0e5e", "\t" + uht_native_bool("UAnimInstance", "bCanUseParallelUpdateAnimation",
                                                      "bCanUseParallelUpdateAnimation_DEPRECATED", 0x0010000020000000)),
        3725: ("57d416d12401", Blank(3728)),
        3729: ("ba533e272970", "\t" + uht_native_bool("UAnimInstance", "bRunUpdatesInWorkerThreads",
                                                      "bRunUpdatesInWorkerThreads_DEPRECATED", 0x0010000020000000)),
        3736: ("1a19d89a8bb3", ""),                                    # DeltaTime
        3737: ("fb17e405c8cb", ""),
        3752: ("71724d73b215", (3752, uht_float_property("UAnimInstance", "DeltaTime", "DeltaTime_DEPRECATED",
                                                          0x0010000020000000))),
        3756: ("16f3089ebfcd", (3756, 3764)),                          # PropPointers
        3764: ("1e757380da54", ""),
        3765: ("08bfde4db3c5", ""),
        3766: ("cce52a134c3f", ""),
        3767: ("f6b9602dc7ec", ""),
        3768: ("bb1394df2b38", (3768, 3766)),
        3771: ("997ac908e203", ""),
        3772: ("fb17e405c8cb", ""),
        3774: ("c8ca52413f3b", (3774, 3771)),
    },
    # 4.19's FFontOutlineSettings (ENGINE_DIFFERENCES #48): bSeparateFillAlpha after OutlineColor.
    # The reference's records (0x043798C0) give the struct 0x28 bytes (ours 0x20), OutlineMaterial
    # at 0x8 and OutlineColor at 0x10, and list bSeparateFillAlpha first (UHT lists the last
    # member first); its SetBit (0x02452A50) stores to 0x20. FSlateFontInfo, which holds it, is
    # 0x58 bytes with TypefaceFontName at 0x48 (ours 0x50 and 0x40).
    "Runtime/SlateCore/Public/Fonts/SlateFontInfo.h": {
        46: ("bf966004ae87", ""),
        47: ("97994bdd8ea4", ""),
        55: ("0a36b4a8f774", (55, 47)),
        59: ("2d848f35899e", "\t\t, OutlineMaterial(nullptr)"),
        60: ("51d6bf4df0f5", "\t\t, OutlineColor(FLinearColor::Black)"),
        61: ("2af72dadf968", "\t\t, bSeparateFillAlpha(false)"),
        66: ("2d848f35899e", "\t\t, OutlineMaterial(nullptr)"),
        67: ("51d6bf4df0f5", "\t\t, OutlineColor(InColor)"),
        68: ("b2b584f73717", "\t\t, bSeparateFillAlpha(false)"),
    },
    GENERATED + "Build/Win64/UE4/Inc/SlateCore/SlateFontInfo.gen.cpp": {
        346: ("d0d901525a7d", (348,)),                                 # the records in the reference's order
        347: ("8109e76a56dd", (346,)),
        348: ("76bb99b26552", (347,)),
    },
    # FSlateBrush without 4.20's cached rendering resource (ENGINE_DIFFERENCES #49). The reference's
    # records (0x04379060) give the brush 0x78 bytes (ours 0x88), and the SetBit functions of
    # bIsDynamicallyLoaded and bHasUObject (0x0145AC40, 0x0145AC20) set bits of 0x70, where 4.20
    # puts the 0x10-byte ResourceHandle. With it 4.20 deprecated FSlateDrawElement::MakeBox's handle
    # argument ("Storing and passing in a FSlateResourceHandle to MakeBox is no longer
    # necessary"); the reference still has that overload (0x021A4870). GetRenderingResource asks
    # the renderer each time, as 4.20's UpdateRenderingResource does (inferred: the reference's
    # callers are not measured).
    "Runtime/SlateCore/Public/Styling/SlateBrush.h": {
        212: ("646b25ddfadd", ""),
        313: ("cd43c3ae912d", "\tFSlateResourceHandle GetRenderingResource() const"),
        315: ("b90b904b58a6", ""),
        316: ("60ba4b2daa4e", ""),
        317: ("6350d362adf3", "\t\treturn UpdateRenderingResource();"),
        318: ("c2b7df6201fd", ""),
        320: ("bdc7d9b77ee8", ""),
        326: ("646b25ddfadd", ""),
        331: ("e33bf6d0b864", "\tFSlateResourceHandle UpdateRenderingResource() const;"),
        373: ("b5899d517142", ""),
        374: ("9bf266d6017a", ""),
    },
    "Runtime/SlateCore/Private/Styling/SlateBrush.cpp": {
        87: ("823e9b5cd86e", "FSlateResourceHandle FSlateBrush::UpdateRenderingResource() const"),
        91: ("fea9f5136361", "\t\treturn FSlateApplicationBase::Get().GetRenderer()->GetResourceHandle(*this);"),
        92: ("c2b7df6201fd", "\t}\treturn FSlateResourceHandle();"),
    },
    "Runtime/SlateCore/Private/Brushes/SlateDynamicImageBrush.cpp": {
        45: ("646b25ddfadd", ""),
    },
    "Runtime/SlateRHIRenderer/Private/SlateRHIResourceManager.cpp": {
        849: ("7d70098d51c0", ""),
    },
    # UGameViewportClient's 4.19 title safe zone (ENGINE_DIFFERENCES #50). The reference's records
    # put DebugProperties at 0x48 and World at 0x88 (ours 0x78). Its constructor (0x01FE85E0)
    # zeroes DebugProperties and SplitscreenInfo (0x68), stores 0.9, 0.9, 0.8 and 0.8 to
    # 0x58-0x64, ViewModeIndex at 0x9C and calls SplitscreenInfo.Init with 6: 4.19's
    # FTitleSafeZoneArea TitleSafeZone, which 4.20 removed (the struct is still in TitleSafeZone.h).
    "Runtime/Engine/Classes/Engine/GameViewportClient.h": {
        71: ("3fab6764e9d5", (71, "struct FTitleSafeZoneArea TitleSafeZone;")),
    },
    "Runtime/Engine/Private/GameViewportClient.cpp": {
        164: ("da39a3ee5e6b", "\tTitleSafeZone.MaxPercentX = 0.9f; TitleSafeZone.MaxPercentY = 0.9f; "
                              "TitleSafeZone.RecommendedPercentX = 0.8f; TitleSafeZone.RecommendedPercentY = 0.8f;"),
    },
    # 4.19's gameplay framework vtables (ENGINE_DIFFERENCES #51-#56; APlayerController's and the
    # mesh components' lines are in their entries above). AGameModeBase has no
    # GetPlayerControllerClassToSpawnForSeamlessTravel: in the vtable at 0x037ABCA8 our Logout
    # (slot 228, 0x02001950) is slot 227, the deprecated PreLogin (empty, folded at 0x0126F320) is
    # slot 222 and PreLogin(FUniqueNetIdRepl) (0x02005B00) calls it at +0x6F0, and the bodies at
    # slots 217-219 are SwapPlayerControllers, HandleSeamlessTravelPlayer and PostSeamlessTravel in
    # the image's name order. Both HandleSeamlessTravelPlayers (AGameModeBase's 0x01FFCE20,
    # AGameMode's 0x01FFCA70) pass the old controller's class ([PC+0x10]) to
    # SpawnPlayerControllerCommon (+0x7C8); AGameMode's compares it with PlayerControllerClass
    # (+0x338, through TSubclassOf's IsChildOf test) first.
    "Runtime/Engine/Classes/GameFramework/GameModeBase.h": {
        247: ("14376653bbfc", ""),                                     # GetPlayerControllerClassToSpawnForSeamlessTravel
    },
    "Runtime/Engine/Private/GameModeBase.cpp": {
        542: ("459189e6f588", Blank(552)),
        561: ("e73f34cd5636", "\t\tUClass* PCClassToSpawn = PC->GetClass();"),
    },
    "Runtime/Engine/Private/GameMode.cpp": {
        414: ("e73f34cd5636", ""),
        416: ("443549d4b04e", "\tif (PC && PC->GetClass() != PlayerControllerClass)"),
        421: ("3b939015abb1", "\t\t\tAPlayerController* const NewPC = SpawnPlayerControllerCommon(PC->IsLocalPlayerController() ? "
                              "ROLE_SimulatedProxy : ROLE_AutonomousProxy, PC->GetFocalLocation(), PC->GetControlRotation(), "
                              "PC->GetClass());"),
    },
    # APlayerCameraManager has no UpdatePhotographyPostProcessing: in the vtable at 0x0382ECC0 slot
    # 217 holds a folded `return true` (AllowPhotographyMode) and our ApplyAudioFade (slot 219,
    # 0x022047E0) is slot 218. FCameraPhotographyManager::Get (0x01E9E3E0), the only reader of its
    # singleton besides Destroy, is called from UpdatePhotographyCamera and the photography
    # support test alone, so ULocalPlayer::CalcSceneView applies no photography post-processing.
    "Runtime/Engine/Classes/Camera/PlayerCameraManager.h": {
        672: ("fde27eaa3a9c", ""),
    },
    "Runtime/Engine/Private/PlayerCameraManager.cpp": {
        1027: ("e677608d3fa1", Blank(1030)),
    },
    # ULocalPlayer caches a TSharedPtr<const FUniqueNetId>, 4.19's, not 4.20's FUniqueNetIdRepl:
    # the records put ViewportClient at 0x58 (ours 0x70) and ControllerId at 0xF0, and
    # GetPreferredUniqueNetId (0x020A5250) copies a shared pointer from 0x48/0x50, tests it and
    # FUniqueNetId::IsValid, and returns 16 bytes. The getters keep 4.20's FUniqueNetIdRepl
    # return types (the reference's return the shared pointer: measured, not modelled).
    "Runtime/Engine/Classes/Engine/LocalPlayer.h": {
        169: ("d2feea31d916", "\tTSharedPtr<const FUniqueNetId> CachedUniqueNetId;"),
    },
    "Runtime/Engine/Private/LocalPlayer.cpp": {
        850: ("12b0902ff876", Blank(853)),                             # UpdatePhotographyPostProcessing
        1588: ("f961fbeef18d", "\treturn (FUniqueNetIdRepl(CachedUniqueNetId) == UniqueIdFromController);"),
    },
    # UCharacterMovementComponent's K2_FindFloor and K2_ComputeFloorDist are not virtual: in the
    # vtable at 0x0375F5B0 ComputeFloorDist (ours slot 263) is slot 262 (0x01EE0AF0) and
    # FloorSweepTest (ours 265, 0x01EE4910) slot 263; execK2_FindFloor (0x023F2DD0) calls
    # 0x01EE8370 directly.
    "Runtime/Engine/Classes/GameFramework/CharacterMovementComponent.h": {
        1813: ("2fab58fef1f4", NONVIRTUAL),
        1842: ("5a2498819f78", NONVIRTUAL),
    },
    # 4.19's RHI command context (ENGINE_DIFFERENCES #57). The reference's FD3D11DynamicRHI
    # constructor stores its vtables at 0x03546020 (primary, 202 slots like ours), 0x03546670
    # (the command context, 92 slots; ours 89) and 0x03546950 (the deprecated context, 4 slots;
    # ours 5). Its device context is at 0x80 and its device at 0x88 (ours 0x1E0 and 0x1F0; 71 near
    # misses read them): IRHICommandContext has no FRHIRenderPassInfo (0x160 bytes; 4.19's render
    # passes were objects, and the context vtable's last 7 slots are their functions, not 4.20's
    # 5: measured, not modelled), and the Aftermath handle is not compiled (NV_AFTERMATH=0,
    # tools/engine/ue_target.py). 4.20's RHIEndRenderPass resolves from the stored info; without
    # it those bodies are empty. The context vtable lines up with ours slot for slot up to
    # RHIUpdateTextureReference but for one extra empty virtual: the reference's slots 0xD8 and
    # 0xE0 both hold the folded empty body (0x0126F320) where ours has RHIDiscardRenderTargets
    # alone, in D3D11's vtable and in OpenGL's (0x035F1980). Its name and which of the two it is
    # are not known (4.18's RHIPollOcclusionQueries had an empty default there; unconfirmed).
    "Runtime/RHI/Public/RHIContext.h": {
        252: ("5f6e258f6ca2", "	virtual void RHIEndRenderQuery(FRenderQueryRHIParamRef RenderQuery) = 0; "
                              "virtual void RHIUnidentifiedEmptySlot() {}"),
        581: ("295d3cd7fa9b", ""),
        586: ("e20256f25e95", Blank(601)),
        637: ("0bc66f0a4cc9", ""),
    },
    "Runtime/D3D12RHI/Private/D3D12CommandContext.h": {
        334: ("559d0814d8b4", Blank(337)),
    },
    "Runtime/OpenGLDrv/Private/OpenGLRenderTarget.cpp": {
        1141: ("86dbcffecc43", Blank(1145)),
    },
    "Runtime/VulkanRHI/Private/VulkanRenderTarget.cpp": {
        1474: ("295d3cd7fa9b", ""),
        1502: ("fed8a1768bf7", "	if (false)"),
    },
    # 4.19's D3D11 state cache has no depth bounds (ENGINE_DIFFERENCES #59): RHISetViewport
    # (0x01611490) reads the cached viewport at 0x18F0 (ours 0x1A68), 0x178 below ours where the
    # device and its context are 0x168 and 0x160 below; StateCache's own device context follows
    # its vtable pointer directly. The two 4.20 setters test GSupportsDepthBoundsTest alone.
    "Runtime/Windows/D3D11RHI/Private/D3D11StateCachePrivate.h": {
        65: ("9ff66865977e", Blank(67)),
    },
    "Runtime/Windows/D3D11RHI/Private/D3D11StateCache.cpp": {
        307: ("41c55d94fc1c", Blank(309)),
    },
    "Runtime/Windows/D3D11RHI/Private/D3D11Commands.cpp": {
        1954: ("9692465f8cac", Blank(1956)),
    },
    # FD3D11DynamicRHI without 4.20's occlusion query batch counters (ENGINE_DIFFERENCES #60):
    # RHIBeginScene (0x01606D70) increments SceneFrameCounter at this+0x3E18 and stores
    # ResourceTableFrameCounter at this+0x3E20 (its this is the context, 0x18 in; ours 0x3F90 and
    # 0x3FA0): one int32, PresentCounter, lies between them where ours has three, and the bound
    # uniform buffers follow at 0x3E40 (ours 0x3FC0).
    "Runtime/Windows/D3D11RHI/Private/D3D11Query.cpp": {
        17: ("9bdeb10f4d43", Blank(19)),
        24: ("869e0896d528", Blank(25)),
        87: ("41631a82548e", ""),
    },
    # 4.19's FRHITexture has no virtual GetSizeXYZ (ENGINE_DIFFERENCES #58): the reference's
    # FD3D11TextureReference vtable (0x03545C98) has 9 slots, GetTextureReference (0x020EC430) at
    # 0x28, two folded null getters, then GetTextureBaseRHI (0x01653D60) at 0x40 where ours has it
    # at 0x48; 28 near misses in the D3D11, D3D12 and Vulkan RHIs call +0x40 for our +0x48. Made
    # non-virtual, not removed: 4.20's two callers still compile.
    "Runtime/RHI/Public/RHIResources.h": {
        462: ("cfdec5ddd644", NONVIRTUAL),
        613: ("c3fac14410e4", NONVIRTUAL),
        648: ("c3fac14410e4", NONVIRTUAL),
        684: ("c3fac14410e4", NONVIRTUAL),
        712: ("c3fac14410e4", NONVIRTUAL),
        737: ("c3fac14410e4", NONVIRTUAL),
    },

    # 4.19's material classes (ENGINE_DIFFERENCES #62-#65).

    # UMaterialInterface implements IBlendableInterface alone (ENGINE_DIFFERENCES #62): its
    # reflection (Z_Construct_UClass_UMaterialInterface, 0x024869B0) lists one interface and no
    # AssetUserData; SubsurfaceProfile is at 0x30 (ours 0x38), LightmassSettings at 0x40 and
    # TextureStreamingData at 0x58 (ours 0x60); UMaterial's one secondary vtable (0x037D9540) has
    # 3 slots, the last OverrideBlendableSettings; its destructor (0x020BF910) frees
    # TextureStreamingData at 0x58 and releases ParentRefFence at 0x38, nothing at 0x70. Every
    # UMaterialInstance property is 0x18 below ours (PhysMaterial 0x70, ours 0x88).
    # Its vtable has no SaveShaderStableKeysInner and no IsScalarParameterUsedAsAtlasPosition
    # (ENGINE_DIFFERENCES #63): in UMaterialInstance's (0x037E9A70) AppendReferencedTextures
    # (slot 106) is followed by the empty GetLightingGuidChain and a false
    # UpdateLightmassTextureTracking, then GetCastShadowAsMasked (slot 109, ours 110);
    # GetScalarParameterValue (slot 114, bOveriddenOnly in r9b) is followed by a false
    # GetScalarCurveParameterValue and GetVectorParameterValue (116), and GetRefractionSettings
    # (123, ours 125) by GetGroupName; SetForceMipLevelsToBeResident (0x020FA440) is slot 135, ours
    # 137. The image holds no curve atlas class and no shader stable key string; it holds
    # UMaterialExpressionChannelMaskParameter, so IsVectorParameterUsedAsChannelMask stays.
    # The generated header's private property offsets (__PPO__, expanded by GENERATED_UCLASS_BODY)
    # name AssetUserData; that macro is redefined without it before the class.
    "Runtime/Engine/Classes/Materials/MaterialInterface.h": {
        46: ("30bb07d11131", ""),                                      # MATUSAGE_GeometryCache
        199: ("da39a3ee5e6b", "#undef Engine_Source_Runtime_Engine_Classes_Materials_MaterialInterface_h_207_PRIVATE_PROPERTY_OFFSET"),
        203: ("da39a3ee5e6b", "#define Engine_Source_Runtime_Engine_Classes_Materials_MaterialInterface_h_207_PRIVATE_PROPERTY_OFFSET "
                              "FORCEINLINE static uint32 __PPO__LightmassSettings() { return STRUCT_OFFSET(UMaterialInterface, LightmassSettings); } "
                              "FORCEINLINE static uint32 __PPO__TextureStreamingData() { return STRUCT_OFFSET(UMaterialInterface, TextureStreamingData); }"),
        205: ("d2db4ade4d58", "class UMaterialInterface : public UObject, public IBlendableInterface"),
        236: ("ccb98a1cdfa1", ""),
        237: ("6576c6c08262", ""),                                     # AssetUserData
        241: ("0298f1a4f1ba", Blank(245)),                             # IInterface_AssetUserData
        501: ("2bdf54e14910", NONVIRTUAL),                             # SaveShaderStableKeysInner
        680: ("713181e782e6", NONVIRTUAL),                             # IsScalarParameterUsedAsAtlasPosition
    },
    "Runtime/Engine/Private/Materials/MaterialInterface.cpp": {
        626: ("e8810c5363fc", Blank(663)),                             # the three AssetUserData functions
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/MaterialInterface.gen.cpp": {
        71: ("cc10d3c0529d", ""),                                      # MATUSAGE_GeometryCache
        592: ("9f079ae43d68", Blank(599)),                             # AssetUserData's records
        694: ("0eb3074fb158", Blank(711)),
        766: ("e9bb59c461d2", ""),
        767: ("a91d5c3ffe45", ""),
        779: ("5ffa40f55876", ""),                                     # IInterface_AssetUserData
    },
    "Runtime/Engine/Classes/Materials/MaterialInstance.h": {
        # The parameter value structs keep 4.20's ParameterName_DEPRECATED in shipping, reflected as
        # ParameterName (ENGINE_DIFFERENCES #66; see the twenty-seventh batch's MaterialInstance.gen.cpp).
        64: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        67: ("da39a3ee5e6b", "#if WITH_EDITORONLY_DATA"),   # 
        108: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        111: ("236b2c747eac", ""),   # #endif
        149: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        152: ("236b2c747eac", ""),   # #endif
        190: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        193: ("236b2c747eac", ""),   # #endif
        405: ("6f31fc8a091e", NONVIRTUAL),
        591: ("a9da910baacd", NONVIRTUAL),
    },
    # UMaterial's members (ENGINE_DIFFERENCES #64). Its reflection lists no bContactShadows,
    # bWriteOnlyAlpha, bUsedWithGeometryCache or CachedQualityLevelsUsed (TwoSided is bit 4 of
    # 0x700, ours bit 5; bGenerateSphericalParticleNormals bit 1 of 0x73C, ours bit 2;
    # bUsedWithStaticLighting bit 14, ours bit 16), and the image no MATUSAGE_GeometryCache
    # (MATUSAGE_NiagaraMeshParticles is there). It lists the fork's
    # MaterialSharedInputCollectionInfos at 0x790, after MaterialParameterCollectionInfos (0x780):
    # its FMaterialSharedInputCollectionInfo (Z_Construct_UScriptStruct_..., 0x02479460) holds
    # StateId at 0 and SharedInputCollection at 0x10. The destructor (0x020BF910) frees
    # ExpressionTextureReferences at 0x8A8, releases ReleaseFence at 0x8A0, destroys
    # LoadedMaterialResources at 0x830, a set at 0x7E0 (HashSize at 0x828, its hash at 0x820,
    # bit array at 0x800, elements at 0x7E0: 4.19's EditorParameters, outside
    # WITH_EDITORONLY_DATA) and the arrays at 0x790 to 0x760; GetMaterialResource (0x020C4D00)
    # indexes MaterialResources[3][4] at 0x840 (ours 0x808), and the size is 0x8B8. The reference's
    # GetQualityLevelUsage (0x020C54B0) calls GetQualityLevelNodeUsage and then tests
    # SP_NumPlatforms: no cache.
    "Runtime/Engine/Classes/Materials/Material.h": {
        283: ("da39a3ee5e6b", "struct FMaterialSharedInputCollectionInfo { FGuid StateId; "
                              "class UMaterialSharedInputCollection* SharedInputCollection; };"),
        300: ("da39a3ee5e6b", "#undef Engine_Source_Runtime_Engine_Classes_Materials_Material_h_317_PRIVATE_PROPERTY_OFFSET"),
        307: ("da39a3ee5e6b", "#define Engine_Source_Runtime_Engine_Classes_Materials_Material_h_317_PRIVATE_PROPERTY_OFFSET "
                              "FORCEINLINE static uint32 __PPO__ShadingModel() { return STRUCT_OFFSET(UMaterial, ShadingModel); } "
                              "FORCEINLINE static uint32 __PPO__ExpressionTextureReferences() { return STRUCT_OFFSET(UMaterial, ExpressionTextureReferences); }"),
        466: ("bbec2678f900", ""),
        467: ("f48ae46445cf", ""),                                     # bContactShadows
        547: ("d3cde7e9c2c1", ""),
        548: ("44e91e504cc1", ""),                                     # bWriteOnlyAlpha
        631: ("3ade51484e16", ""),
        632: ("74c9176cf6b2", ""),                                     # bUsedWithGeometryCache
        777: ("da39a3ee5e6b", "\tTArray<FMaterialSharedInputCollectionInfo> MaterialSharedInputCollectionInfos;"),
        853: ("f6b9602dc7ec", (855,)),                                 # EditorParameters
        855: ("aff2c61c2d2f", "#if WITH_EDITORONLY_DATA"),
        863: ("642d942dcd30", ""),
        864: ("41630733ffdc", ""),                                     # CachedQualityLevelsUsed
        902: ("5724502368f7", NONVIRTUAL),                             # IsScalarParameterUsedAsAtlasPosition
        1625: ("a9da910baacd", NONVIRTUAL),                            # SaveShaderStableKeysInner
    },
    "Runtime/Engine/Private/Materials/Material.cpp": {
        836: ("f90444b92afc", ""),                                     # bContactShadows = false
        1221: ("14277421de03", ""),                                    # MATUSAGE_GeometryCache
        1572: ("535c8d6a13a5", Blank(1575)),
        1601: ("8016ae2d0ff8", ""),
        1673: ("e16debe5c7c1", "\t\t|| Usage == MATUSAGE_Clothing;"),
        1674: ("4c0b9199da96", ""),
        3410: ("656f70b61e53", Blank(3415)),                           # CachedMaterialQualityNodeUsage
        3468: ("586b73ffbc23", ""),
        3470: ("f4659e38aca0", ""),
        3471: ("d8445539357e", Blank(3482)),
        5332: ("d8aa5f1f947a", ""),                                    # CanReferenceTexture
        5333: ("d88f687d5907", "\t\t\tif (ReferencedTexture)"),
        5335: ("e4bc469e2b6e", "\t\t\t\tInOutTextures.AddUnique(ReferencedTexture);"),
    },
    "Runtime/Engine/Private/Materials/MaterialShared.cpp": {
        857: ("4d0ae0cf199b", ""),                                     # FMaterialResource::ShouldWriteOnlyAlpha
        860: ("6bfe83e8fe36", ""),                                     # ::ShouldDoContactShadows
        887: ("f5cf713e3b9b", Blank(890)),                             # ::IsUsedWithGeometryCache
    },
    GENERATED + "Build/Win64/UE4/Inc/Engine/Material.gen.cpp": {
        1051: ("b00336db391a", Blank(1055)),                           # CachedQualityLevelsUsed
        1271: ("cd277595dcad", Blank(1275)),                           # bUsedWithGeometryCache
        1341: ("d24ea9218093", Blank(1345)),                           # bWriteOnlyAlpha
        1416: ("2ecdfad0f6dc", Blank(1420)),                           # bContactShadows
        1597: ("46a4e1564f80", Blank(1604)),
        2070: ("4c45717b77cf", Blank(2080)),
        2236: ("dcf03df986df", Blank(2247)),
        2412: ("3b9247c52ad5", Blank(2424)),
        2689: ("db5cf13a7021", ""),
        2690: ("9cdd4579523c", ""),
        2743: ("1d9033185c95", ""),
        2757: ("7734ac7c5b0e", ""),
        2774: ("e9a7128411f6", ""),
    },
    # UMaterialExpression has no virtual CanReferenceTexture (ENGINE_DIFFERENCES #65): in its
    # vtable (0x037DCA00) GetReferencedTexture (slot 72, null) is followed by the two id getters
    # (slots 73 and 74, ours 74 and 75), and the eight shifted expression classes' later slots are
    # one lower. Its callers are 4.19's: UMaterial::AppendReferencedTextures (0x020C0FF0) and
    # UMaterialFunction's (0x020C12D0) add each non-null GetReferencedTexture with AddUnique, and
    # UMaterialExpression::NeedsLoadForClient (0x020C8CA0) returns GetReferencedTexture() != null.
    "Runtime/Engine/Classes/Materials/MaterialExpression.h": {
        239: ("a1b0d6d4ed8e", NONVIRTUAL),
    },
    "Runtime/Engine/Classes/Materials/MaterialExpressionCurveAtlasRowParameter.h": {
        28: ("f14edd9c5a43", NONVIRTUAL),
    },
    "Runtime/Engine/Classes/Materials/MaterialExpressionFontSample.h": {
        43: ("db84e2fcecd1", NONVIRTUAL),
    },
    "Runtime/Engine/Classes/Materials/MaterialExpressionTextureBase.h": {
        55: ("db84e2fcecd1", NONVIRTUAL),
    },
    "Runtime/Landscape/Classes/Materials/MaterialExpressionLandscapeLayerBlend.h": {
        93: ("db84e2fcecd1", NONVIRTUAL),
    },
    "Runtime/Landscape/Classes/Materials/MaterialExpressionLandscapeLayerSample.h": {
        38: ("db84e2fcecd1", NONVIRTUAL),
    },
    "Runtime/Landscape/Classes/Materials/MaterialExpressionLandscapeLayerSwitch.h": {
        51: ("db84e2fcecd1", NONVIRTUAL),
    },
    "Runtime/Landscape/Classes/Materials/MaterialExpressionLandscapeLayerWeight.h": {
        50: ("db84e2fcecd1", NONVIRTUAL),
    },
    "Runtime/Landscape/Classes/Materials/MaterialExpressionLandscapeVisibilityMask.h": {
        34: ("db84e2fcecd1", NONVIRTUAL),
    },
    "Runtime/Engine/Private/Materials/MaterialExpressions.cpp": {
        603: ("b9d2b36ba608", "\treturn MutableThis->GetReferencedTexture() != nullptr;"),
        10054: ("badf07d57517", ""),
        10055: ("cc971baa799e", "\t\t\tif (ReferencedTexture)"),
        10057: ("e4bc469e2b6e", "\t\t\t\tInOutTextures.AddUnique(ReferencedTexture);"),
    },
    # 4.19's material parameter values (ENGINE_DIFFERENCES #66). The reference's struct records
    # (Z_Construct_UScriptStruct_FScalarParameterValue 0x02487560, FVectorParameterValue 0x024875C0,
    # FTextureParameterValue 0x02487590, FFontParameterValue 0x02487380) list ParameterName at 0, flags
    # 0x0010000020000000 (deprecated, not editor-only), ParameterInfo at 8 and the value at 0x18; sizes
    # 0x30, 0x38, 0x30 and 0x38. UMaterialInstance::GetScalarParameterValue (0x020EAE40) steps 0x30 through
    # ScalarParameterValues and reads the value at +0x18. UHT strips _DEPRECATED from a property's name
    # and sets the deprecated flag, so this is 4.20's ParameterName_DEPRECATED without its editor-only
    # guard. Its records are compiled in shipping, without the editor-only flag; FScalarParameterValue's
    # AtlasData stays editor-only, its records moved after ParameterName's.
    GENERATED + "Build/Win64/UE4/Inc/Engine/MaterialInstance.gen.cpp": {
        78: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        83: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        127: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        133: ("1340216bb097", "\tconst UE4CodeGen_Private::FNamePropertyParams Z_Construct_UScriptStruct_FFontParameterValue_Statics::NewProp_ParameterName = { UE4CodeGen_Private::EPropertyClass::Name, \"ParameterName\", RF_Public|RF_Transient|RF_MarkAsNative, (EPropertyFlags)0x0010000020000000, 1, nullptr, STRUCT_OFFSET(FFontParameterValue, ParameterName_DEPRECATED), METADATA_PARAMS(Z_Construct_UScriptStruct_FFontParameterValue_Statics::NewProp_ParameterName_MetaData, ARRAY_COUNT(Z_Construct_UScriptStruct_FFontParameterValue_Statics::NewProp_ParameterName_MetaData)) };"),   # const UE4CodeGen_Private::FNamePropertyParams Z_Construct_UScriptStruc
        134: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        140: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        142: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        208: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        213: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        250: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        256: ("8ed19d260fd3", "\tconst UE4CodeGen_Private::FNamePropertyParams Z_Construct_UScriptStruct_FTextureParameterValue_Statics::NewProp_ParameterName = { UE4CodeGen_Private::EPropertyClass::Name, \"ParameterName\", RF_Public|RF_Transient|RF_MarkAsNative, (EPropertyFlags)0x0010000020000000, 1, nullptr, STRUCT_OFFSET(FTextureParameterValue, ParameterName_DEPRECATED), METADATA_PARAMS(Z_Construct_UScriptStruct_FTextureParameterValue_Statics::NewProp_ParameterName_MetaData, ARRAY_COUNT(Z_Construct_UScriptStruct_FTextureParameterValue_Statics::NewProp_ParameterName_MetaData)) };"),   # const UE4CodeGen_Private::FNamePropertyParams Z_Construct_UScriptStruc
        257: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        262: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        264: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        330: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        335: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        372: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        378: ("730160d476a4", "\tconst UE4CodeGen_Private::FNamePropertyParams Z_Construct_UScriptStruct_FVectorParameterValue_Statics::NewProp_ParameterName = { UE4CodeGen_Private::EPropertyClass::Name, \"ParameterName\", RF_Public|RF_Transient|RF_MarkAsNative, (EPropertyFlags)0x0010000020000000, 1, nullptr, STRUCT_OFFSET(FVectorParameterValue, ParameterName_DEPRECATED), METADATA_PARAMS(Z_Construct_UScriptStruct_FVectorParameterValue_Statics::NewProp_ParameterName_MetaData, ARRAY_COUNT(Z_Construct_UScriptStruct_FVectorParameterValue_Statics::NewProp_ParameterName_MetaData)) };"),   # const UE4CodeGen_Private::FNamePropertyParams Z_Construct_UScriptStruc
        379: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        384: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        386: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        452: ("f6b9602dc7ec", ""),   # #if WITH_EDITORONLY_DATA
        461: ("fb17e405c8cb", ""),   # #endif // WITH_EDITORONLY_DATA
        497: ("f6b9602dc7ec", "#if WITH_METADATA"),   # #if WITH_EDITORONLY_DATA
        498: ("68578d26c6fc", (505,)),   # #if WITH_METADATA
        499: ("91f062e42b6c", (506,)),   # const UE4CodeGen_Private::FMetaDataPairParam Z_Construct_UScriptStruct
        500: ("e4cc1fab1c1b", (507,)),   # { "ModuleRelativePath", "Classes/Materials/MaterialInstance.h" },
        501: ("479fc7c06b96", "#endif"),   # };
        502: ("236b2c747eac", "\tconst UE4CodeGen_Private::FNamePropertyParams Z_Construct_UScriptStruct_FScalarParameterValue_Statics::NewProp_ParameterName = { UE4CodeGen_Private::EPropertyClass::Name, \"ParameterName\", RF_Public|RF_Transient|RF_MarkAsNative, (EPropertyFlags)0x0010000020000000, 1, nullptr, STRUCT_OFFSET(FScalarParameterValue, ParameterName_DEPRECATED), METADATA_PARAMS(Z_Construct_UScriptStruct_FScalarParameterValue_Statics::NewProp_ParameterName_MetaData, ARRAY_COUNT(Z_Construct_UScriptStruct_FScalarParameterValue_Statics::NewProp_ParameterName_MetaData)) };"),   # #endif
        503: ("5e6e312f82aa", "#if WITH_EDITORONLY_DATA"),   # const UE4CodeGen_Private::FStructPropertyParams Z_Construct_UScriptStr
        504: ("68578d26c6fc", "#if WITH_METADATA"),   # #if WITH_METADATA
        505: ("0207511a9068", (499,)),   # const UE4CodeGen_Private::FMetaDataPairParam Z_Construct_UScriptStruct
        506: ("e4cc1fab1c1b", (500,)),   # { "ModuleRelativePath", "Classes/Materials/MaterialInstance.h" },
        507: ("479fc7c06b96", (501,)),   # };
        508: ("236b2c747eac", "#endif"),   # #endif
        509: ("c731cf3694da", (503,)),   # const UE4CodeGen_Private::FNamePropertyParams Z_Construct_UScriptStruc
        515: ("f6b9602dc7ec", (517,)),   # #if WITH_EDITORONLY_DATA
        516: ("2d397907792f", "#if WITH_EDITORONLY_DATA"),   # (const UE4CodeGen_Private::FPropertyParamsBase*)&Z_Construct_UScriptSt
        517: ("0c5cab7443da", (516,)),   # (const UE4CodeGen_Private::FPropertyParamsBase*)&Z_Construct_UScriptSt
    },
    # 4.19's vtables (ENGINE_DIFFERENCES #67-#70). UOnlineEngineInterface's (0x037FD428, 114 slots, ours
    # 116): after GetDefaultOnlineSubsystemName (slot 76, NAME_None) come the two shared-pointer getters
    # (0x00621EB0, slots 77 and 78) and GetPlayerNickname (0x02134C30, "INVALID"): no
    # GetReplicationHashForSubsystem or GetSubsystemFromReplicationHash (4.20's net id type hashes).
    # OnlineSubsystemUtils, which overrides them, is not built.
    "Runtime/Engine/Public/Net/OnlineEngineInterface.h": {
        78: ("af01d22d4a7b", NONVIRTUAL),   # virtual uint8 GetReplicationHashForSubsystem(FName InSubsystemName) co
        87: ("c4db42cdb7af", NONVIRTUAL),   # virtual FName GetSubsystemFromReplicationHash(uint8 InHash) const { re
    },
    # UInstancedStaticMeshComponent's (0x037BA090): AddInstance (slot 275, 0x02043CD0) is followed by
    # UpdateInstanceTransform, RemoveInstance and ClearInstances, then GetInstancesOverlappingSphere at
    # 279 (ours 280): no PreAllocateInstancesMemory. The hierarchical and foliage components follow.
    "Runtime/Engine/Classes/Components/InstancedStaticMeshComponent.h": {
        156: ("d767b859c618", NONVIRTUAL),   # virtual void PreAllocateInstancesMemory(int32 AddedInstanceCount);
    },
    "Runtime/Engine/Classes/Components/HierarchicalInstancedStaticMeshComponent.h": {
        214: ("72eca9d73dfd", NONVIRTUAL),   # virtual void PreAllocateInstancesMemory(int32 AddedInstanceCount) over
    },
    # UNavFilter_AIControllerDefault's (0x036E7920, 73 or 74 slots, ours 73): slot 71 is the folded empty
    # body and 72 (0x01D97DB0) the three-argument InitializeFilter (it walks Areas with Filter in r9);
    # GetSimpleFilterForAgent is 73 (ours 72). 4.19 keeps the deprecated two-argument overload, empty.
    # MSVC lays overloads out in reverse order of declaration, so it is declared after the other.
    "Runtime/NavigationSystem/Public/NavFilters/NavigationQueryFilter.h": {
        155: ("da39a3ee5e6b", "\tvirtual void InitializeFilter(const ANavigationData& NavData, FNavigationQueryFilter& Filter) const {}"),   # 
    },
    # UWidgetAnimation's (0x0367D208, 81 slots, ours 84): LocateBoundObjects (73) is followed by
    # GetMovieScene (74, 0x01BA93F0, returns the member at 0x3C8), GetParentObject (75), the false
    # AllowsSpawnableObjects, UnbindPossessableObjects, the null MakeSpawnableTemplateFromInstance, the
    # false CanRebindPossessable and the true CanAnimateObject (80), its last: UMovieSceneSequence has
    # no GatherExpiredObjects, CreatePossessable or CreateSpawnable. ULevelSequence's overrides follow.
    "Runtime/MovieScene/Public/MovieSceneSequence.h": {
        90: ("5312bfa9fe84", NONVIRTUAL),   # virtual void GatherExpiredObjects(const FMovieSceneObjectCache& InObje
        153: ("3211ef18a899", NONVIRTUAL),   # virtual FGuid CreatePossessable(UObject* ObjectToPossess) { return FGu
        158: ("f07a07928b7b", NONVIRTUAL),   # virtual FGuid CreateSpawnable(UObject* ObjectToSpawn) { return FGuid()
    },
    "Runtime/LevelSequence/Public/LevelSequence.h": {
        44: ("d4938ca6364d", NONVIRTUAL),   # virtual void GatherExpiredObjects(const FMovieSceneObjectCache& InObje
        59: ("335e672e9f56", NONVIRTUAL),   # virtual FGuid CreatePossessable(UObject* ObjectToPossess) override;
        60: ("079ece4f371e", NONVIRTUAL),   # virtual FGuid CreateSpawnable(UObject* ObjectToSpawn) override;
    },
    # 4.19's media player (ENGINE_DIFFERENCES #71-#73). FMediaPlayerFacade's constructor (0x025CF080)
    # stores three vtables, zeroes DesiredPlayerName (0x18) and the five sample sinks (0x20-0x6F), stores
    # the new FMediaSampleCache (0x178 bytes) at 0x70, initializes CriticalSection at 0x78 (spin count
    # 4000), zeroes CurrentUrl (0xA0) and LastRate (0xB0), builds MediaEvent (0xC0, compaction threshold
    # at 0x120), zeroes Player (0x130) and PlayerGuid (0x140) and builds QueuedEvents at 0x150: 0x160
    # bytes, ours 0x180. No TimeDelay, BlockOnTime or NextVideoSampleTime. Its GetTime (0x025D1A00)
    # returns the player's time unchanged, TickFetch (0x025D3AC0) processes the caption, subtitle and
    # video samples once (no block on fetch), and ProcessVideoSamples (0x025D2CD0) has
    # ProcessSubtitleSamples' form and size (0x175 bytes). TickFetch calls IMediaPlayer::TickFetch at
    # +0x78 and TickInput (0x025D3CB0) TickInput at +0x80, ours +0x80 and +0x88: IMediaPlayer has no
    # SetNativeVolume. UMediaPlayer's reflection (Z_Construct_UClass_UMediaPlayer 0x025DE900) lists 62
    # functions, without GetTimeDelay, SetTimeDelay, SetBlockOnTime or SetNativeVolume, and no TimeDelay:
    # HorizontalFieldOfView at 0xD4 (ours 0xE0), PlayerGuid at 0x170 (ours 0x180).
    "Runtime/Media/Public/IMediaPlayer.h": {
        212: ("1cc10dfd3fd3", NONVIRTUAL),   # virtual bool SetNativeVolume(float Volume)
    },
    "Runtime/MediaUtils/Public/MediaPlayerFacade.h": {
        59: ("a77f21b3fdaa", ""),   # FTimespan TimeDelay;
        531: ("2458295d816f", ""),   # void SetBlockOnTime(const FTimespan& Time);
        574: ("8da8d3ffdcf4", ""),   # bool SetNativeVolume(float Volume);
        662: ("b8cfec5f9625", ""),   # bool BlockOnFetch() const;
        751: ("ed173bf60e65", ""),   # FTimespan BlockOnTime;
        769: ("608907f73f7e", ""),   # FTimespan NextVideoSampleTime;
    },
    "Runtime/MediaUtils/Private/MediaPlayerFacade.cpp": {
        70: ("17334db72787", "\t: Cache(new FMediaSampleCache)"),   # : TimeDelay(FTimespan::Zero())
        71: ("f9e6ea0cbeb9", "\t, LastRate(0.0f)"),   # , BlockOnTime(FTimespan::MinValue())
        72: ("d29be85fb1f1", ""),   # , Cache(new FMediaSampleCache)
        73: ("69fd040e810c", ""),   # , LastRate(0.0f)
        74: ("a1bb2d6187dd", ""),   # , NextVideoSampleTime(FTimespan::MinValue())
        191: ("27c823398b95", ""),   # BlockOnTime = FTimespan::MinValue();
        291: ("638353c84f18", "\treturn Player.IsValid() ? Player->GetControls().GetTime() : FTimespan::Zero();"),   # if (!Player.IsValid())
        292: ("ffebbb4e6ebe", Blank(301)),   # { .. return Result;
        524: ("beac0399552b", Blank(527)),   # void FMediaPlayerFacade::SetBlockOnTime(const FTim .. }
        564: ("7992d33acd39", Blank(572)),   # bool FMediaPlayerFacade::SetNativeVolume(float Vol .. }
        609: ("0e553e6fccc7", Blank(645)),   # bool FMediaPlayerFacade::BlockOnFetch() const .. }
        665: ("637c82366a49", ""),   # NextVideoSampleTime = FTimespan::MinValue();
        928: ("c86daa0da77a", "\tProcessCaptionSamples(Samples, TimeRange);"),   # bool Blocked = false;
        929: ("761f5e37486b", "\tProcessSubtitleSamples(Samples, TimeRange);"),   # FDateTime BlockedTime;
        930: ("da39a3ee5e6b", "\tProcessVideoSamples(Samples, TimeRange);"),   # 
        931: ("ee44a5fe61ca", Blank(964)),   # while (true) .. }
        1112: ("f3426f66f7d6", "\t\tif (Sample.IsValid() && !VideoSampleSinks.Enqueue(Sample.ToSharedRef(), FMediaPlayerQueueDepths::MaxVideoSinkDepth))"),   # if (!Sample.IsValid())
        1114: ("8adf98dba67d", "\t\t\t#if MEDIAPLAYERFACADE_TRACE_SINKOVERFLOWS"),   # continue;
        1115: ("c2b7df6201fd", "\t\t\t\tUE_LOG(LogMediaUtils, VeryVerbose, TEXT(\"PlayerFacade %p: Video sample sink overflow\"), this);"),   # }
        1116: ("da39a3ee5e6b", "\t\t\t#endif"),   # 
        1117: ("cd833a86ab84", "\t\t}"),   # UE_LOG(LogMediaUtils, VeryVerbose, TEXT("PlayerFacade %p: Fetched vide
        1118: ("db60b082f996", Blank(1132)),   #  .. }
    },
    "Runtime/MediaAssets/Public/MediaPlayer.h": {
        65: ("da39a3ee5e6b", "#undef Engine_Source_Runtime_MediaAssets_Public_MediaPlayer_h_74_PRIVATE_PROPERTY_OFFSET"),   # 
        66: ("da39a3ee5e6b", "#define Engine_Source_Runtime_MediaAssets_Public_MediaPlayer_h_74_PRIVATE_PROPERTY_OFFSET FORCEINLINE static uint32 __PPO__Playlist() { return STRUCT_OFFSET(UMediaPlayer, Playlist); } FORCEINLINE static uint32 __PPO__PlaylistIndex() { return STRUCT_OFFSET(UMediaPlayer, PlaylistIndex); } FORCEINLINE static uint32 __PPO__HorizontalFieldOfView() { return STRUCT_OFFSET(UMediaPlayer, HorizontalFieldOfView); } FORCEINLINE static uint32 __PPO__VerticalFieldOfView() { return STRUCT_OFFSET(UMediaPlayer, VerticalFieldOfView); } FORCEINLINE static uint32 __PPO__ViewRotation() { return STRUCT_OFFSET(UMediaPlayer, ViewRotation); } FORCEINLINE static uint32 __PPO__PlayerGuid() { return STRUCT_OFFSET(UMediaPlayer, PlayerGuid); }"),   # 
        1032: ("0d59b5b86a7a", ""),   # UPROPERTY(BlueprintReadOnly, Category=Playback)
        1033: ("a77f21b3fdaa", ""),   # FTimespan TimeDelay;
    },
    "Runtime/MediaAssets/Private/Assets/MediaPlayer.cpp": {
        38: ("55d4cc44f7ea", ""),   # , TimeDelay(FTimespan::Zero())
        288: ("0ec9d2f04648", Blank(291)),   # FTimespan UMediaPlayer::GetTimeDelay() const .. }
        543: ("e54f74c2a22e", Blank(547)),   # void UMediaPlayer::SetBlockOnTime(const FTimespan& .. }
        574: ("98666fb7901f", Blank(577)),   # bool UMediaPlayer::SetNativeVolume(float Volume) .. }
        607: ("49964c9ddd97", Blank(611)),   # void UMediaPlayer::SetTimeDelay(FTimespan InTimeDe .. }
        781: ("00c6349bcf67", ""),   # PlayerFacade->TimeDelay = TimeDelay;
    },
    GENERATED + "Build/Win64/UE4/Inc/MediaAssets/MediaPlayer.gen.cpp": {
        48: ("7a76605d8635", ""),   # MEDIAASSETS_API UFunction* Z_Construct_UFunction_UMediaPlayer_GetTimeD
        83: ("9440fc36944d", ""),   # MEDIAASSETS_API UFunction* Z_Construct_UFunction_UMediaPlayer_SetBlock
        86: ("f7080c9df329", ""),   # MEDIAASSETS_API UFunction* Z_Construct_UFunction_UMediaPlayer_SetNativ
        88: ("43b91fe2eab1", ""),   # MEDIAASSETS_API UFunction* Z_Construct_UFunction_UMediaPlayer_SetTimeD
        271: ("6005d4523b45", ""),   # { "GetTimeDelay", &UMediaPlayer::execGetTimeDelay },
        304: ("5b8ea1af5919", ""),   # { "SetBlockOnTime", &UMediaPlayer::execSetBlockOnTime },
        307: ("9315e6d1fc8d", ""),   # { "SetNativeVolume", &UMediaPlayer::execSetNativeVolume },
        309: ("c85b04613929", ""),   # { "SetTimeDelay", &UMediaPlayer::execSetTimeDelay },
        1094: ("8ad71cfa0393", Blank(1127)),   # struct Z_Construct_UFunction_UMediaPlayer_GetTimeD .. }
        2477: ("c6f4b65752bb", Blank(2518)),   # struct Z_Construct_UFunction_UMediaPlayer_SetBlock .. }
        2601: ("5291ec0d4a15", Blank(2643)),   # struct Z_Construct_UFunction_UMediaPlayer_SetNativ .. }
        2687: ("bd76cef498f5", Blank(2720)),   # struct Z_Construct_UFunction_UMediaPlayer_SetTimeD .. }
        3106: ("8d4256b5410c", Blank(3109)),   # #if WITH_METADATA .. static const UE4CodeGen_Privat
        3213: ("249dc8bdf8a7", ""),   # { &Z_Construct_UFunction_UMediaPlayer_GetTimeDelay, "GetTimeDelay" }, 
        3246: ("7b90590f266e", ""),   # { &Z_Construct_UFunction_UMediaPlayer_SetBlockOnTime, "SetBlockOnTime"
        3249: ("650a4817f954", ""),   # { &Z_Construct_UFunction_UMediaPlayer_SetNativeVolume, "SetNativeVolum
        3251: ("fe6c1b38cb7d", ""),   # { &Z_Construct_UFunction_UMediaPlayer_SetTimeDelay, "SetTimeDelay" }, 
        3314: ("105a8888a4c8", Blank(3321)),   # #if WITH_METADATA .. const UE4CodeGen_Private::FStr
        3482: ("ca1415e6e5d7", ""),   # (const UE4CodeGen_Private::FPropertyParamsBase*)&Z_Construct_UClass_UM
    },
}


def line_hash(line: str) -> str:
    return hashlib.sha1(line.strip().encode("utf-8", errors="surrogateescape")).hexdigest()[:12]


def block_hash(lines: list[str]) -> str:
    """Hash of a run of lines (a Blank entry's): their stripped texts joined by newlines."""
    text = "\n".join(x.strip() for x in lines)
    return hashlib.sha1(text.encode("utf-8", errors="surrogateescape")).hexdigest()[:12]


def patch_text(rel: str, text: str) -> str:
    """text (an engine file's decoded contents) with its patches applied."""
    patches = PATCHES.get(rel)
    if not patches:
        return text
    lines = text.split("\n")
    original = list(lines)
    for n, (h, new) in sorted(patches.items()):
        if isinstance(new, Blank):
            if new.last < n or new.last > len(lines) or block_hash(original[n - 1:new.last]) != h:
                raise SystemExit(f"layout patch {rel}:{n}-{new.last} does not match the engine tree")
            if any(n < k <= new.last for k in patches):
                raise SystemExit(f"layout patch {rel}:{n}-{new.last} overlaps another entry")
            for k in range(n, new.last + 1):
                lines[k - 1] = "\r" if original[k - 1].endswith("\r") else ""
            continue
        if n > len(lines) or line_hash(lines[n - 1]) != h:
            raise SystemExit(f"layout patch {rel}:{n} does not match the engine tree "
                             f"({line_hash(lines[n - 1]) if n <= len(lines) else 'past the end'} != {h})")
        lines[n - 1] = replacement(original, n, new) + ("\r" if lines[n - 1].endswith("\r") else "")
    return "\n".join(lines)


def replacement(original: list[str], n: int, new) -> str:
    """The text that replaces line n (1-based) of original."""
    if new == DEVIRTUALIZE:
        line = original[n - 1].rstrip("\r")
        if "virtual " not in line:
            raise SystemExit(f"layout patch line {n} has no virtual to remove")
        return line.replace("virtual ", "", 1).replace(" override", "", 1)   # nothing to override
    if new == NONVIRTUAL:
        line = original[n - 1].rstrip("\r")
        out = re.sub(r"\bvirtual\s+", "", line, count=1)
        out = re.sub(r"\s*\b(?:final|override)\b", "", out)
        out = re.sub(r"\)(\s*(?:const\s*)?)=\s*0\s*;", r")\1;", out, count=1)
        if out == line:
            raise SystemExit(f"layout patch line {n} has nothing to make non-virtual")
        return out
    if isinstance(new, tuple):
        return " ".join(original[x - 1].strip() if isinstance(x, int) else x for x in new)
    return new


def engine_rel(path: Path) -> str | None:
    """path relative to Engine/Source, posix-style; a file under Engine/Intermediate (UHT's
    generated code) as GENERATED + its path below it; None elsewhere."""
    p = Path(os.path.normpath(path))
    try:
        return p.relative_to(Path(os.path.normpath(T.ENGINE_SOURCE))).as_posix()
    except ValueError:
        pass
    try:
        return GENERATED + p.relative_to(Path(os.path.normpath(T.ENGINE / "Intermediate"))).as_posix()
    except ValueError:
        return None


def source_path(rel: str) -> Path:
    """The engine file a PATCHES key names."""
    return T.ENGINE / rel if rel.startswith(GENERATED) else T.ENGINE_SOURCE / rel


def roots() -> list[str]:
    """The include roots that hold a patched header (their module's Public, Classes or Private
    directory, or a third-party SDK's Include directory). A Private root is no include root of
    other modules, but its own .cpp files find its headers beside them; tools/engine/overlay.py
    compiles every .cpp under a mirrored root through an overlay whose quote includes name the
    mirror."""
    out = []
    for rel in PATCHES:
        if Path(rel).suffix in HEADER_SUFFIXES:
            if rel.startswith(GENERATED):
                raise SystemExit(f"layout patch {rel}: generated headers are not patched")
            parts = rel.split("/")
            at = next((i for i, p in enumerate(parts) if p in ("Public", "Classes", "Private")), None)
            if at is None and parts[0] == "ThirdParty":
                at = next((i for i, p in enumerate(parts) if p.lower() == "include"), None)
            if at is None:
                raise SystemExit(f"layout patch {rel}: no Public, Classes, Private or ThirdParty "
                                 f"Include directory to mirror")
            root = "/".join(parts[:at + 1])
            if root not in out:
                out.append(root)
    return sorted(out)


def mirrored_root(path: str | Path) -> str | None:
    """The mirrored root an include directory or file (absolute, or relative to Engine/Source)
    lies in, or None."""
    p = Path(path)
    if not p.is_absolute():
        p = T.ENGINE_SOURCE / p
    rel = engine_rel(p)
    if rel is None:
        return None
    low = rel.lower()
    for r in roots():
        if low == r.lower() or low.startswith(r.lower() + "/"):
            return r
    return None


def holds_mirrored_root(path: str | Path) -> bool:
    """Whether an include directory (absolute, or relative to Engine/Source) is an ancestor of
    a mirrored root, so that "<rest of the root>/..." includes through it reach the root."""
    p = Path(path)
    if not p.is_absolute():
        p = T.ENGINE_SOURCE / p
    rel = engine_rel(p)
    if rel is None:
        return False
    low = "" if rel == "." else rel.lower()
    return any(low == "" or r.lower().startswith(low + "/") for r in roots())


def mirror_path(path: str | Path) -> Path:
    """Where an include directory or file of a mirrored root is in the mirror."""
    p = Path(path)
    if not p.is_absolute():
        p = T.ENGINE_SOURCE / p
    return MIRROR / engine_rel(p)


def _encode(raw: bytes) -> tuple[bytes, str]:
    """(byte order mark, decoded text) of an engine file."""
    if raw.startswith(b"\xff\xfe"):
        return raw[:2], raw[2:].decode("utf-16-le")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[:3], raw[3:].decode("utf-8", errors="surrogateescape")
    return b"", raw.decode("utf-8", errors="surrogateescape")


def mirrored_file(src: Path) -> bytes:
    """The mirror's copy of one file of a mirrored root: the file itself, with its patches."""
    raw = src.read_bytes()
    rel = engine_rel(src)
    if src.suffix.lower() not in HEADER_SUFFIXES or rel not in PATCHES:
        return raw
    bom, text = _encode(raw)
    text = patch_text(rel, text)
    if bom == b"\xff\xfe":
        return bom + text.encode("utf-16-le")
    return bom + text.encode("utf-8", errors="surrogateescape")


_LOCK = threading.Lock()
_STAMP_LOCK = threading.Lock()
_PREPARED = False
_STAMP: Path | None = None


def stamp() -> Path:
    """A file whose contents name the patches and roots: rewritten only when they change, so
    that build.py recompiles the units that search a mirror exactly then."""
    global _STAMP
    with _STAMP_LOCK:
        if _STAMP is None:
            path = MIRROR / ".patches"
            text = repr((MIRROR_FORMAT, roots(), sorted((k, sorted(v.items())) for k, v in PATCHES.items())))
            digest = hashlib.sha1(text.encode()).hexdigest() + "\n"
            if not path.exists() or path.read_text() != digest:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(digest)
            _STAMP = path
    return _STAMP


def prepare() -> list[Path]:
    """Write the mirrors (only files that changed). The mirrored root directories."""
    global _PREPARED
    with _LOCK:
        if not _PREPARED:
            stamp()
            for r in roots():
                base = T.ENGINE_SOURCE / r
                for dirpath, _, names in os.walk(base):
                    for n in names:
                        src = Path(dirpath) / n
                        dst = mirror_path(src)
                        data = mirrored_file(src)
                        if not dst.exists() or dst.read_bytes() != data:
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            dst.write_bytes(data)
            _PREPARED = True
    return [MIRROR / r for r in roots()]


def check() -> int:
    """Check every patch against the engine tree; print what each changes. A file named twice in
    PATCHES (or a line twice in one file's patches) is an error: the dict literal would keep only
    the last, silently dropping the others."""
    bad = 0
    import ast
    for node in ast.walk(ast.parse(Path(__file__).read_text(encoding="utf-8"))):
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        if (isinstance(node, (ast.Assign, ast.AnnAssign)) and getattr(target, "id", None) == "PATCHES"
                and isinstance(node.value, ast.Dict)):
            files = [ast.unparse(k) for k in node.value.keys]
            for f in sorted({f for f in files if files.count(f) > 1}):
                print(f"DUPLICATE  file {f} is named {files.count(f)} times in PATCHES")
                bad += 1
            for k, v in zip(node.value.keys, node.value.values):
                if isinstance(v, ast.Dict):
                    nums = [ast.unparse(x) for x in v.keys]
                    for n in sorted({n for n in nums if nums.count(n) > 1}):
                        print(f"DUPLICATE  line {n} of {ast.unparse(k)}")
                        bad += 1
    for rel, patches in sorted(PATCHES.items()):
        src = source_path(rel)
        _, text = _encode(src.read_bytes())
        lines = text.split("\n")
        for n, (h, new) in sorted(patches.items()):
            if isinstance(new, Blank):
                got = block_hash(lines[n - 1:new.last]) if new.last <= len(lines) else None
            else:
                got = line_hash(lines[n - 1]) if n <= len(lines) else None
            ok = got == h
            bad += not ok
            print(f"{'ok ' if ok else 'BAD'} {rel}:{n} -> {new!r}")
    print("mirrored roots:", ", ".join(roots()))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(check())
