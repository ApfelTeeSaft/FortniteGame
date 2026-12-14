# Status

Stage 1 (exact-match client decompilation): **in progress**. A validated decrypted image of
the reference build now supplies plaintext function bodies. Stages 2–4 have not started.

| Item | State (verified 2026-11-29) |
| --- | --- |
| Reference | `FortniteClient-Win64-Shipping.exe`, 82,298,304 bytes, SHA-256 `9731a6b5…eb449102`, linked 2018-02-14, `++Fortnite+Release-2.5-CL-3889387`, version resource `4.20.0-3889387` |
| Decrypted reference | Owner-supplied PE dump, SHA-256 `c81fe58a…2f97370`, local only. After un-rebasing all 788,029 DIR64 sites it is byte-identical to the original over 23.5 MB of linker-produced plaintext. Prologues verify for 157,439 of 157,632 primary functions with unwind codes (99.88 %). See `analysis/decrypted-reference.json` |
| Compiler evidence | Rich header: Utc1900 C/C++ build 24215, Linker 14.00.24215, no LTCG product ids. The local v140 `cl.exe` is 19.00.24215.1 and its objects carry `@comp.id` prodid 261, build 24215 |
| VS2019 solution | `FortniteGameCode.sln` `ClientShipping\|x64` (toolset v140) builds with 0 errors and 0 warnings |
| Exact functions | **60,903 / 157,719** primary `.pdata` functions (38.61 %, 8,579,343 bytes):
- 2 matching on-disk plaintext (SEH filter funclets);
- 190 hand-reconstructed functions matching the decrypted image;
- 53 generated GameplayAbilities attribute getters (`tools/codegen/attribute_getters.py`);
- 23,545 engine functions compiled from the local UE4.20 tree (`tools/engine/`;
  `docs/REVERSE_ENGINEERING.md`, "Bulk engine reconstruction", "Engine line numbers" and
  "Engine class layouts");
- 37,094 generated UHT functions:
  - classes: 11,095 UFunction creators, 3,283 `Z_Construct_UClass_*`, 2,800 `GetPrivateStaticClass`,
    1,180 `StaticRegisterNatives*`, 3,280 `FCompiledInDefer` initializers and 1,417 exec thunks
    (1,164 of virtual natives, 253 of native accessors);
  - packages: 626 package-scope delegate creators and 71 `Z_Construct_UPackage_*`;
  - USTRUCTs: 2,104 `Z_Construct_UScriptStruct_*`, 2,058 `StaticStruct`, 1,782 `NewStructOps`,
    2,101 `StaticRegisterNatives` and 2,106 `FCompiledInDeferStruct` initializers;
  - UENUMs: 1,088 `Z_Construct_UEnum_*`, 1,016 `<Enum>_StaticEnum` and 1,087 `FCompiledInDeferEnum` initializers;
- 19 compiler-generated helpers the generated code calls (struct destructors, copy and move
  members, container instances; `tools/matching/map_callees.py`).

Generated code is compiled in 224 unity units in the reference's recovered source order (`docs/REVERSE_ENGINEERING.md`, "Module layout model"). Every relocation is resolved from independent or leave-one-out evidence. Also exact, outside the denominator: 1,216 `StaticClass` thunks, 3,174 `AutoInitialize` initializers, 212 leaf exec thunks, 254 native accessors, 200 vector-constant initializers, a leaf helper (`FFortMultiSizeBrush`'s constructor), `FCommandLine::IsInitialized`, 50 hand-written leaves without `.pdata` (Kismet math, Core date, colour and string helpers, `FmodReportError`) and 41 dynamic initializers of the Kismet and UnrealMath units |
| Engine and game | By module (`python tools/analysis/module_split.py`, `analysis/module-split.json`):
- engine (modules of the local UE4.20 tree, engine plugins included): **40,983 exact of 87,462** (46.86 %);
- game (`FortniteGame`, `FortniteUI` and the game's own plugins): 19,918 of 51,835 (38.43 %);
- prebuilt third-party libraries (PhysX, ICU, FreeType, libcurl, OpenSSL, WebRTC, OpenEXR, ...): 0 of 13,622;
- unwind funclets and exit-time destructors: 2 of 4,800.

1,230 unplaced functions lie between anchors of different groups (690 classed engine, 540 game).
Since the twenty-sixth batch 49 functions moved from game to engine: five newly placed engine template
copies outvote the sparse game anchors around them. They are most likely game code
(`docs/REVERSE_ENGINEERING.md`, "Engine and game shares") |
| Pipeline stages | Tracked apart (`python tools/progress/generate.py`, `pipeline`): 157,719 identified; 72,509 reconstructed and compiled; 60,903 exact; 11,606 needing investigation, queued by cause in `analysis/match-queue.json` (`tools/matching/match_queue.py`). `tools/matching/regressions.py` reports exact matches lost against `HEAD` |
| Relocation-equivalent | 11,313 in the denominator, mostly:
- 10,625 engine functions (`tools/engine/`): each still has a field no independent evidence resolves;
- 483 `GetPrivateStaticClass` bodies, 453 of them waiting only on `InternalConstructor<C>`;
- 25 registrars and `StaticStruct`s waiting on string-literal copies;
- statics next to items not modelled yet.

293 are `partial`: 287 engine functions whose masked bytes match but one field resolves, by
evidence, to an address the reference does not hold; one enum registration initializer (shared literal copy), three exec thunks
whose virtual natives were misidentified (inlined natives; see `docs/REVERSE_ENGINEERING.md`, "Exec
thunk parameters"), `MinimumAreaRectangle` (8 bytes of protector-written alignment padding) and
the `ConvexHull2D` copy it calls (register allocation; "Eleventh family"). The per-manifest counts are in `analysis/functions-uht-*.json` |
| Named functions | 28,028 denominator functions (17.77 %):
- from UHT reflection tables: 7,886 exec thunks, 11,102 `Z_Construct_UFunction_*` creators, and
  registrar/`GetPrivateStaticClass` pairs for 1,180 attributed classes (`analysis/reflection-natives.json`);
- 5,273 native implementations called by their exec thunks, 5,232 of them high-confidence
  (`analysis/native-implementations.json`);
- 1,407 more virtual-function implementations from class vtables (`analysis/vtables.json`).

Outside the denominator: 1,374 leaf exec thunks and 1,731 leaf natives. Class vtables: 3,299 located,
1,797 slots named from 1,995 virtual natives |
| Whole-file identity | Not achievable as things stand: encrypted bodies on disk, a protector section and rewritten import references, a patched entry stub, and an Authenticode signature |
| IDA | IDA Professional 9.4 `idat.exe` headless export verified on a test binary. The reference has not been analysed in IDA yet |

## Protector effects that matching must account for

* Function bodies are encrypted on disk; the dump supplies them.
* The protector built its own import table in `.idata`. In the decrypted image 25,348
  `call [rip+X]` sites and all 761 import thunks reference that table. Only 62 call sites
  still reference the original linker IAT at the start of `.rdata`. `__imp_X` therefore
  resolves to either named slot of the same import; the manifest records which one matched.
* The section slack after the export, exception and resource directories, the `_RDATA` tail
  and all of `.gfids` hold protector code, not original data.

## Next verifiable tasks

Work follows `CLAUDE.md`'s adaptive workflow:
- Batches are sized by dependency: 50–200 functions where a systematic cause applies, fewer
  where layouts must be investigated.
- Reconstruction continues while non-exact functions wait in `analysis/match-queue.json`. The
  largest groups get systematic fixes before function-specific ones.
- `tools/matching/regressions.py` gates each commit.

Largest queue groups (2026-11-24):
- Engine (bulk, `tools/engine/`): 10,625 relocation-equivalent engine functions; 32,701 compiled
  functions match several reference functions and 93,543 none (per-module symbol counts). Systematic
  fixes next (`docs/REVERSE_ENGINEERING.md`, "Bulk engine reconstruction"): the internal fork's
  remaining class layouts. Modelled ("Engine class layouts"): the vtables of `UObject`,
  `IAssetRegistry`, `FArchive` (with its members), eight derived classes, `FMaterial`,
  `FReferenceCollector`, `UAnimInstance`, `FUniqueNetId`, `FDynamicRHI` (its D3D11/D3D12
  overrides through mirrored `Private` roots) and `FDeferredCleanupInterface`; `AActor`'s
  and `FBodyInstance`'s members; `SWidget` without layout caching, with the fork's parent pointers; `UWidget`'s 4.19 interface;
  the January 2018 PhysX SDK's `PxScene` and `PxSceneDesc`, with 4.19's `SubstepSimulationEnd`;
  its NvCloth `Cloth`, with 4.19's cloth teleport and `FClothingActorNv`; 4.19's
  `FNavAgentProperties::PreferredNavData` and `UNavMovementComponent`'s weak path follower;
  `AController` without `OnNewPawn` and `APlayerController`'s single latent force feedback map;
  `USkinnedMeshComponent` without socket overrides and `USkeletalMeshComponent` without 4.20's
  cloth properties and collision sources; `UEngine` without 4.19's absent members (timestep,
  timecode, eye tracker, pre-render delegate) and `IDynamicResolutionState` without
  `IsSupported`; the animation assets without 4.20's preview mesh and node mapping
  interfaces, and `FReferenceSkeleton` without `bOnlyOneRootAllowed`; `UAnimInstance`'s 4.19
  members (`DeltaTime` reflected in shipping, bools for 4.20's bitfields); `FGCObject` without
  `bReferenceAdded` and `FVulkanDynamicRHI` without `TotalPresentCount`; `FSceneView`'s 4.19 head
  (no stored init options, a second view uniform buffer), `FPostProcessSettings` and
  `FCameraLensSettings` without diaphragm DOF, and `UCineCameraComponent`'s editor-only focus
  plane; `FFontOutlineSettings`' 4.19 member order, `FSlateBrush` without 4.20's cached resource
  handle and `UGameViewportClient`'s 4.19 title safe zone; the gameplay framework's 4.19
  vtables (`APlayerController` without `SetDisableHaptics`, `AGameModeBase` without the seamless
  travel class getter, `APlayerCameraManager` without photography post-processing, non-virtual
  K2 floor and anim-instance-class functions, no `UpdateVisualizeLODString`) and
  `ULocalPlayer`'s shared-pointer net id; 4.19's RHI command context (no stored render pass
  info, one more empty virtual), `FD3D11StateCacheBase` without depth bounds, `FD3D11DynamicRHI`
  without occlusion batch counters or Aftermath, and a non-virtual `FRHITexture::GetSizeXYZ`; 4.19's material classes (`UMaterialInterface` with `IBlendableInterface` alone and without 4.20's stable shader key and curve atlas virtuals, `UMaterial` without 4.20's usage bits and quality cache but with shipping `EditorParameters` and the fork's shared input array, and a non-virtual `UMaterialExpression::CanReferenceTexture`); 4.19's material parameter values (`ParameterName` in shipping); 4.19's media player (`FMediaPlayerFacade` without 4.20's time delay, block on time and next video sample time, `IMediaPlayer` without `SetNativeVolume`, `UMediaPlayer` without `TimeDelay` and four UFunctions); the vtables of `UOnlineEngineInterface` (no replication hash functions), the instanced static mesh components (no `PreAllocateInstancesMemory`), `UNavigationQueryFilter` (the deprecated `InitializeFilter` overload) and `UMovieSceneSequence` (three fewer virtuals); seven post-process pass inputs; the per-platform uniform buffer cache of `FShaderType` and `FVertexFactoryType`,
  28 shader platforms (no Lumin), and native delegates' inline storage (a target setting).
  Measured but not modelled: `UPrimitiveComponent`'s streaming flags (one bit fewer), `UPhysicsSettings` (4.19's
  `FRigidBodyErrorCorrection`, no kinematic pair flags or broadphase settings), the fork's
  HTTP request classes,
  `FAnimNode_Base`'s vtable (`ResetDynamics` without the teleport type, no
  `GetLODThreshold`), `FAnimInstanceProxy` (`0x580` bytes, ours `0x5E0`), `FBoneContainer`
  without 4.20's retarget source cache, the RHI command context's tail (7 slots after
  `RHIUpdateTextureReference`, ours 5), 4.19's `FMediaPlayerFacade::TickFetch` (the player's time
  read directly), `SRetainerWidget` (about `0x50` larger: the reference keeps its
  dynamic material at `0x750` and texture parameter at `0x758`, ours `0x708`), the Vulkan RHI's tail (debug-report members compiled in shipping, an
  unidentified dword at `0xB8`), `FSceneView` and `FMinimalViewInfo` without 4.20's `StereoIPD`,
  `FOV` and `DesiredFOV` (FOV view-distance scaling and stereo capture), `FViewInfo` (`0x26E0`
  bytes, ours `0x2700`), `UPathFollowingComponent`'s members (0xE0 later),
  `FConsoleVariable*` data, `FText` histories, `IFileManager`'s vtable and Slate's `FArguments`,
  the vtables of `UNetDriver`, `USoundWave`, `UNavArea`,
  `UMovieSceneSection`, `UCheatManager` and `ARecastNavMesh`, and `FAudioDevice`'s members
  (`python tools/engine/nearmiss.py --survey` ranks them; `python tools/engine/vtable_shifts.py`
  lists the shifted vtables). Eight functions are
  relocation-equivalent or unplaced that were exact before the class layouts. Three are
  `FExternalTextureRegistry::Get`, `TShadowDepthVS<2,0,1,0>::ShouldCompilePermutation` and
  `FVoiceModule`'s registrant: declaring the cache's 28-entry array reorders their units' data
  (ENGINE_DIFFERENCES #25). `UDeveloperSettings::GetCategoryName`'s statics lose to a longer run
  of newly observed neighbours 8 bytes off (`FDistanceFieldVolumeTextureAtlas::InitializeIfNeeded`'s,
  placed with `FDynamicRHI`). The others are the light-shaft
  task, `FWidget3DHitTester`'s constructor and the sky-light task (each a vtable only neighbours
  place, now across corrected classes), and `FLargeMemoryWriter::GetArchiveName` (another
  class's folded getter, equal to ours only while `FArchive` was too large; the class itself is
  most likely not linked). With `AActor`'s members 9 more; `FDeferredCleanupInterface` and
  the comparator's changes of 2026-11-29 made 6 of them exact again. The 3 left:
  - the body at `0x00B87EB0`, once placed as `AMaterialInstanceActor`'s destructor, which is
    another class's and is no longer placed (a correction);
  - `NewObject<UCameraAnimInst>`: it and `APlayerCameraManager::PostInitializeComponents`
    each resolve their shared literal from the other, and their copies lie in different
    reference units;
  - `FSlateRHIFontAtlasFactory`'s constructor: no neighbour of its vtable on either side
    predicts it, and its slots hold no exact function.

  With inline delegates 28 more:
  - 18 `TIntrusiveReferenceController` destructors, other classes' bodies that matched while
    our widgets had heap delegates' sizes (11 are now exact where the reference deletes the
    new size);
  - `FNullHttpRequest::SetContentAsString`: the fork lays the class out its own way, with two
    delegates after the payload and no `OnHeaderReceived` (not modelled);
  - 9 data fields whose neighbours decide differently now that statics holding delegates are
    larger.

  With seven post-process inputs 5 more: shader deleting destructors, other classes' bodies
  that matched while our shaders had the 11-input sizes (4 are now exact elsewhere).

  With `SWidget` 24 more:
  - 17 `TIntrusiveReferenceController` destructors and `SErrorHint::AsWidget`, other classes'
    bodies that matched while our widgets were 0x20 larger (14 are now exact elsewhere);
  - 4 UMG constructors whose vtable no longer resolves: the newly exact `UWidget::IsHovered`
    is not in the reference's `UWidget` vtable, whose interface differs (exact again with
    `UWidget`'s interface, which regressed nothing);
  - a lambda in `PrimitiveDrawingUtils.cpp` and its delegate's `ExecuteIfSafe`: a newly observed
    delegate vtable outvotes its string literal's neighbour.

  With `FSlateBrush` 4 more: three `TIntrusiveReferenceController` deleting destructors and
  `UBorder::ReleaseSlateResources`, bodies that matched while our widgets had 4.20's brush
  sizes. All but `SRetainerWidget`'s controller are now exact at other addresses; no body of
  the reference deletes our new `SRetainerWidget` size.

  With the gameplay framework's vtables 3 more, all relocation-equivalent with matching bytes:
  `IStreamingManager::Tick`, `UGameplayStatics::GetKeyValue` and
  `UGameViewportClient::HandleSetResCommand`. The rebuilt units order their data differently,
  and neither neighbour of the field predicts the reference's address.

  With the RHI command context none. 12 exact addresses changed name: shader-type `Execute`
  bodies and their wrappers, whose names had been rotated while the context lacked a slot.

  With the material classes 4 more, all relocation-equivalent with matching bytes:
  `FMaterialInstanceResource::GameThread_SetParent`'s render command task,
  `FOpenGLBase::ProcessQueryGLInt`, `ToggleForceDefaultMaterial` and
  `UBaseMediaSource::GetAssetRegistryTags`. In each, newly observed neighbours of a data field
  now decide for a prediction the reference does not hold (REVERSE_ENGINEERING, "Twenty-sixth
  batch"). Two placements were corrections: `UMaterial`'s deleting destructor and
  `UMaterialInstanceConstant`'s helper constructor had been placed at other classes' bodies.

  With the media player, the parameter values and four vtables none. 6 exact addresses changed
  name. `UCheatManager::DumpChatState` and four parameter value sorts had been placed under
  other instances' names while the online interface and the value structs had 4.20's layouts.
  A folded lambda destructor is now under another lambda's name, of the same body
  (REVERSE_ENGINEERING, "Twenty-seventh batch").

  See `docs/REVERSE_ENGINEERING.md`, "Sixth batch" to "Twenty-seventh batch". Identical-COMDAT
  folding and discarded COMDAT copies are not in the layout model (a first-definer rule was tried; it cost
  more than it gave). Then the build root
  `D:\Build\++FN25\Sync\` for `__FILE__` literals (with a fix for what it does to data layout
  inference and lambda names), and unity composition. `__LINE__` offsets are done (42 files).
- Hand-written code: 145 primary callers of `FParse::Param` and `FCommandLine::Get`, 101 named
  by their switch literal in the 4.20 tree (`docs/REVERSE_ENGINEERING.md`, "Fourth family").
  Thread-safe statics resolve only within reconstructed clusters of neighbouring functions
  ("Thread-safe statics"); most remaining checks need their neighbours or class members.
- Kismet math: 12 of the 149 `UKismetMathLibrary` native targets are not exact (9 with `.pdata`):
  `MakeDateTime` (relocation-equivalent: `FString::PrintfImpl`), the five `From*` timespan
  natives (relocation-equivalent: two copies of each argument-name literal, "Thirteenth family"),
  `MinimumAreaRectangle` (partial: protector-written padding), `FDateTime::Parse` and
  `FTimespan::Parse` (relocation-equivalent: one-character literals, "Fourteenth family"), and
  three CRT thunks (`logf`, `expf`, `powf`) the natives list names after UFunctions
  (`docs/REVERSE_ENGINEERING.md`, "Eleventh family").
- 25 attribute getters waiting on their static: their reference run follows an object's first
  use, not declaration order ("Attribute getters").
- 453 `GetPrivateStaticClass` bodies waiting only on `InternalConstructor<C>`. 374 of the
  instances are ICF-folded into another class's identical copy. No evidence independent of
  the field says which classes' constructors and vtables are identical. Of the 79 others,
  most have no other member of their run observed unfolded, or sides that disagree with
  neither prediction held.
- 15 package constructors compiled in units of their own: the `.rdata` record bracket of
  their `ReturnPackage` holds two or more free slots.
- 8 creators and package delegates and 6 enum constructors whose static is not predicted:
  at an end of their object's record run, or with several free slots between their record
  neighbours.
- 25 functions waiting on string literals, with two or more plausible copies left: 9 struct
  `StaticRegisterNatives` on pooled `??_C@` literals, the rest on `$SG` copies.
- 66 `StaticEnum` singletons. Their block has both ends free with no `PrivateStaticClass`
  below, their run lies outside a split unit's observed runs, or they are a unit's only enum
  (23). Pinning block ends needs a model of what follows a block: the unit's 1-byte
  registration objects and header statics, in MSVC's own order.
- 22 units hold several `TClassCompiledInDefer` runs while their literals interleave. These
  are single objects whose data comes in batches; that is not modelled.

Done (2026-12-12):
- 4.19's media player, material parameter values and four vtables (`tools/engine/layout.py`;
  ENGINE_DIFFERENCES #66–#73):
  - the parameter value structs with `ParameterName` in shipping (`FScalarParameterValue`
    `0x30` bytes);
  - `FMediaPlayerFacade` without `TimeDelay`, `BlockOnTime` and `NextVideoSampleTime` (now
    `0x160` bytes, the reference's size), with 4.19's `GetTime` and `ProcessVideoSamples` and a
    `TickFetch` without 4.20's block on fetch;
  - `IMediaPlayer` without `SetNativeVolume`, and `UMediaPlayer` without `TimeDelay` and four
    UFunctions;
  - non-virtual replication hash functions in `UOnlineEngineInterface`, a non-virtual
    `PreAllocateInstancesMemory`, three non-virtual `UMovieSceneSequence` functions and 4.19's
    empty `InitializeFilter` overload.

  34,457 engine functions placed (34,291 before), 155 more exact (Engine 66, MediaAssets 45,
  MediaUtils 43, AIModule 1) and none lost. Classes with shifted vtable slots: 2 (8 before).
  Six exact addresses were renamed, as corrections (REVERSE_ENGINEERING, "Twenty-seventh batch").

Done (2026-12-08):
- 4.19's material classes (`tools/engine/layout.py`; ENGINE_DIFFERENCES #62–#66):
  `UMaterialInterface` without `IInterface_AssetUserData`, `SaveShaderStableKeysInner` and
  `IsScalarParameterUsedAsAtlasPosition`; `UMaterial` without 4.20's three usage bits,
  `MATUSAGE_GeometryCache` and the quality level cache, with `EditorParameters` in shipping and
  the fork's `MaterialSharedInputCollectionInfos` (now `0x8B8` bytes, the reference's size); and
  a non-virtual `UMaterialExpression::CanReferenceTexture` with 4.19's callers. The generated
  headers' private property offset macros are redefined without the removed members. 34,291
  engine functions placed (34,171 before), 102 more exact (`UMaterialInstance` 25, `UMaterial`
  22, `FMaterialResource` 9) and 4 lost (data fields, above). Classes with shifted vtable slots:
  8 (22 before).
- 4.19's RHI command context and texture vtable (`tools/engine/layout.py`, `NV_AFTERMATH=0` in
  `tools/engine/ue_target.py`; ENGINE_DIFFERENCES #57–#61): no stored `RenderPassInfo`, one more
  empty context virtual, `FD3D11StateCacheBase` without depth bounds, `FD3D11DynamicRHI` without
  occlusion batch counters or Aftermath (now `0x17CB8` bytes, the reference's size), and a
  non-virtual `FRHITexture::GetSizeXYZ`. 34,171 engine functions placed (34,006 before), 127 more
  exact (D3D11 RHI 98, RHI 11, Vulkan 6, OpenGL 4) and none lost. A second map and compare pass
  renamed 4 wrappers that the first had mapped from rotated names (REVERSE_ENGINEERING,
  "Twenty-fifth batch").

Done (2026-12-07):
- 4.19's gameplay framework vtables and the local player's cached id (`tools/engine/layout.py`;
  ENGINE_DIFFERENCES #51–#56):
  - `APlayerController` without `SetDisableHaptics`;
  - `AGameModeBase` without `GetPlayerControllerClassToSpawnForSeamlessTravel`;
  - `APlayerCameraManager` without `UpdatePhotographyPostProcessing`;
  - non-virtual `K2_FindFloor`, `K2_ComputeFloorDist` and `K2_SetAnimInstanceClass`;
  - no `UpdateVisualizeLODString`;
  - `ULocalPlayer::CachedUniqueNetId` as a shared pointer.

  `tools/engine/vtable_shifts.py` (new) finds where our vtables' slots stop lining up with the
  reference's. 34,006 engine functions placed (33,787 before), 217 more exact (Engine 198, UMG
  16) and 3 lost to data layout. An `APawn` input-order patch was based on misnamed manifest
  entries; the regression check caught it and it was removed (REVERSE_ENGINEERING,
  "Twenty-fourth batch").
- 4.19's Slate brush and font outline, and the viewport client's title safe zone
  (`tools/engine/layout.py`; ENGINE_DIFFERENCES #48–#50). `FSlateBrush` has no cached
  `FSlateResourceHandle` (`0x78` bytes; 4.20's is `0x88`), `FFontOutlineSettings` keeps
  `bSeparateFillAlpha` last, and `UGameViewportClient` keeps `TitleSafeZone`. 33,787 engine
  functions placed (33,060 before), 678 more exact (SlateCore 224, Slate 180, UMG 148, Engine
  109, AppFramework 14) and 4 lost, 3 of them now exact elsewhere (REVERSE_ENGINEERING,
  "Twenty-third batch").
- Engine and game shares (`tools/analysis/module_split.py`, `analysis/module-split.json`):
  each denominator function classed by module, from the module it was compiled from or the
  linker region it lies in (REVERSE_ENGINEERING, "Engine and game shares").

Done (2026-12-06):
- 4.19's `FSceneView` head, no diaphragm DOF and an editor-only focus plane
  (`tools/engine/layout.py`; ENGINE_DIFFERENCES #45–#47). `FSceneView` stores no
  `FSceneViewInitOptions` (`ViewMatrices` at `0xA0`, ours `0x280`) and has a second view
  uniform buffer; `FPostProcessSettings` and `FCameraLensSettings` have no diaphragm DOF
  settings; `UCineCameraComponent` has no plane members in shipping (now `0x8E8` bytes, the
  reference's size). 33,060 engine functions placed (32,861 before), 160 more exact (Engine 74,
  Renderer 47, CinematicCamera 23, MovieSceneTracks 9), none lost. Measured, not modelled:
  4.20's `StereoIPD`, `FOV` and `DesiredFOV` and the rest of `FViewInfo`'s tail
  (REVERSE_ENGINEERING, "Twenty-second batch").
- 4.19's `FGCObject` and the Vulkan RHI root (`tools/engine/layout.py`; ENGINE_DIFFERENCES #43
  and #44). `FGCObject` is its vtable pointer only: `FStreamableManager`'s constructor inlines
  its constructor with no flag store, and the inlined destructors test `GIsRequestingExit`
  instead of `bReferenceAdded`. `FVulkanDynamicRHI` has no `TotalPresentCount` before
  `Instance`, and the reference's `Present` does not increment one. 32,861 engine functions
  placed (32,578 before), 220 more exact (`FSceneViewport` 39, `UMG` 30, `UAssetManager` 21,
  `FRepLayout` 19, the async loader 10, `FVulkanDynamicRHI` 9), none lost. Three
  relocation-equivalent placements are gone: `CreateRHI` (the Vulkan RHI's unmodelled tail),
  a look-alike once placed as `FActiveMovieSceneCaptures::Add`, and
  `SInvalidationPanel::CreateCacheNode` (REVERSE_ENGINEERING, "Twenty-first batch").

Done (2026-12-05):
- 4.19's `UAnimInstance` members (`tools/engine/layout.py`; ENGINE_DIFFERENCES #42): `DeltaTime`
  and three deprecated flags reflected in shipping, bools instead of 4.20's bitfields, no
  `bUsingCopyPoseFromMesh`, `bQueueMontageEvents` after the montage map, and the two recursion
  guards declared unconditionally (names inferred), all from the reference's class records and
  constructor. The proxy pointer moves from `0x330` to `0x350`. 32,578 engine functions placed
  (32,453 before), 94 more exact (`UAnimInstance` 58, `UPlayMontageCallbackProxy` 5,
  `FAnimMontageInstance` 4), none lost. `UAnimInstance` no longer appears among the
  displacement-only near misses (REVERSE_ENGINEERING, "Twentieth batch").
- The unreflected-members contribution (pull request 3), verified and completed before merging
  (REVERSE_ENGINEERING, "Integrating the unreflected-members contribution"):
  - **What it adds:** typed reflected members, delegates, maps and sets in `Classes.gen.h`;
    unreflected members named from their accessors; struct constructors read from the
    reference; and `check_layouts.py`.
  - **Verified:** its generators reproduce its generated code, and the layout checks pass.
  - **Fixed:** the 17 of its 93 new exec thunks that were not exact.
    - `map_callees.py` places the helpers the generated code calls.
    - 405 out-of-line constructors get struct-ops records.
    - Bools at offset 0 are placed; they had been left as `/GS` byte arrays.
    - `FMRMeshConfiguration`'s unreflected `bSendVertexColors` is declared.
    - Defaults copied from `FVector::ZeroVector` and `FRotator::ZeroRotator` are decoded.
    - 4.20's `FReply` is declared, for `FEventReply`.
    - UE4's warning pragmas are added: the build again has no warnings.
  - **Result:** 59,161 exact (127 more), all 93 thunks exact, none lost against `main`.
    One helper is `relocation-equivalent`: it calls a byte-identical `ResizeForCopy` with two
    candidates and no evidence between them.
- 4.20's animation asset interfaces and root flag (`tools/engine/layout.py`; ENGINE_DIFFERENCES
  #41): `UAnimationAsset`, `USkeleton`, `UPhysicsAsset` and `UAnimBlueprint` without
  `IInterface_PreviewMeshProvider`, `USkeletalMesh` and `URig` without
  `INodeMappingProviderInterface` (from the reference's class records), and
  `FReferenceSkeleton` without `bOnlyOneRootAllowed`. 32,453 engine functions placed (32,095
  before), 308 more exact (the two key-lerp codecs 78, `USkinnedMeshComponent` 28,
  `USkeletalMeshComponent` 18, `USkeleton` 17, `UAnimSequence` 16). 3 lost with unchanged
  bytes: one data relocation each, whose neighbours in our objects now lie in a different
  order (REVERSE_ENGINEERING, "Nineteenth batch").

Done (2026-12-04):
- 4.19's `UEngine` members (`tools/engine/layout.py`; ENGINE_DIFFERENCES #40): no navigation
  system config class name, ES3.1 additive complexity count, custom timestep, timecode
  provider or default timecode settings, `PreRenderDelegate` or `EyeTrackingDevice`, and
  `IDynamicResolutionState` without `IsSupported`. 32,095 engine functions placed (31,986
  before), 100 more exact (`UEngine` 33, `UHeadMountedDisplayFunctionLibrary` 8). 2 lost with
  unchanged bytes: a shadow-depth `ShouldCompilePermutation` whose statics are placed by
  neighbours, and its caller (REVERSE_ENGINEERING, "Eighteenth batch").
- 4.19's skinned and skeletal mesh components (`tools/engine/layout.py`; ENGINE_DIFFERENCES
  #39): no `SocketOverrideLookup` (0x50 bytes) or override functions, none of the eleven
  reflected cloth stiffness floats and bools, and no `ClothCollisionSources`. 31,986 engine
  functions placed (31,826 before), 134 more exact (`USkeletalMeshComponent` 86,
  `USkinnedMeshComponent` 15). 4 lost to neighbour decisions with unchanged bytes (listed in
  REVERSE_ENGINEERING, "Seventeenth batch").
- `python` on the path is now a Python 3.11 without capstone; the tools run under the
  Python 3.14 that has it (`pythoncore-3.14-64`).

Done (2026-12-01):
- 4.19's controllers (`tools/engine/layout.py`; ENGINE_DIFFERENCES #38): `AController` without
  `OnNewPawn` (0x78 bytes) or its broadcast, and `APlayerController` with one latent force
  feedback `TMap` instead of 4.20's two sorted maps and handle-based actions. 31,826 engine
  functions placed (31,625 before), 185 more exact (`APlayerController` 75, `AAIController` 32).
  7 lost to neighbour decisions (unchanged bytes; listed in REVERSE_ENGINEERING, "Sixteenth
  batch"). `layout.py` now rejects a file or line named twice in `PATCHES`, after a repeated
  `Controller.h` key had dropped #16's patch.
- Navigation agents before the NavigationSystem split (`tools/engine/layout.py`;
  ENGINE_DIFFERENCES #37): `FNavAgentProperties::PreferredNavData` as 4.19's
  `TSubclassOf<ANavigationData>` (0x20 bytes, with UHT's class record) and
  `UNavMovementComponent`'s path follower as a weak pointer after `MovementState`, unreflected.
  31,625 engine functions placed (31,432 before), 149 more exact (Engine 106, NavigationSystem
  32, AIModule 11; `UCharacterMovementComponent` 80, `ARecastNavMesh` 14). One correction:
  `TArray<FAsyncPathFindingQuery>::ResizeShrink` had matched another type's function while our
  query was 0x10 too large.
- The January 2018 NvCloth (`tools/engine/layout.py`; ENGINE_DIFFERENCES #36): `Cloth`
  without `teleportToLocation` and `ignoreVelocityDiscontinuity` (110 vtable slots for 112),
  4.19's `FClothingSimulationNv::Simulate` (clears the inertia on a teleport, caches no
  velocity) and `FClothingActorNv` without `LastVelocity` and `LastRootTransform` (0x178
  bytes). 31,432 engine functions placed (31,401 before), 31 more exact: ClothingSystemRuntime
  18, Engine 11, AIModule 2. No regressions.
- The January 2018 PhysX SDK (`tools/engine/layout.py`; ENGINE_DIFFERENCES #35): `PxScene`
  without 4.20's asynchronous scene-query update (five virtuals; the reference's DLL has 113
  abstract slots for 118), `PxSceneDesc` without `sceneQueryUpdateMode`, 4.19's
  `FPhysSubstepTask::SubstepSimulationEnd` and no `SubstepCallbackGuard`. The SDK's `Include`
  directory and `Engine/Private` are mirrored roots now. 31,401 engine functions placed
  (31,340 before).
- ICF copies (`tools/engine/map.py`, `tools/matching/compare.py`): symbols proposed at one
  address with equal bytes and equal or folded targets, called there by an unambiguously
  placed function, are recorded as the entry's `icf_copies`. Each copy is checked at the
  address on its own, without bearing on the entry's match. An exact copy resolves its
  callers, unless a placed function calls it elsewhere or it is recorded twice. This
  replaces a name-order tie: mirroring `Engine/Private` renamed its lambdas, and two
  `AAudioVolume` functions lost the sort instantiation they call. 403 copies kept.
- Together 196 more exact: Engine 102, AIModule 43, Core 18, MovieSceneTracks 8, AppFramework
  6, 19 elsewhere; 104 of them resolve a call through an ICF copy, about 68 are physics
  code calling through the scene. No regressions; 113 exact addresses now carry another
  lambda's name (the renaming), not counted as losses.

Done (2026-11-30):
- `UWidget`'s 4.19 interface (`tools/engine/layout.py`; ENGINE_DIFFERENCES #34): `IsHovered` and
  `GetOwningLocalPlayer` not virtual (80 vtable slots, as the reference's), no `UWidget`
  records for `GetOwningLocalPlayer` and `HasMouseCaptureByUser`, and `UUserWidget`'s own
  `GetOwningLocalPlayer` and `SetOwningLocalPlayer` natives, patched into UHT's generated
  code with the reference's flags. 31,340 engine functions placed (31,300 before), 50 more
  exact: UMG 35 (15 constructors whose vtable now resolves, the four of the last batch
  among them), Slate 8, AppFramework, Engine and MoviePlayer 2 each, TimeManagement 1. No
  regressions.
- `SWidget` without 4.20's layout caching, with the fork's parent pointers (`tools/engine/layout.py`;
  ENGINE_DIFFERENCES #32 and #33): 4.19's plain `DesiredSize` and prepass, no `ChildLayoutChanged`
  or `ValidatePathToChild`, inline `GetDesiredSize` and `Invalidate`, detaching with an empty
  pointer, no caching or fast widget path variables. 31,300 engine functions placed (30,465
  before), 687 more exact: Slate 499, SlateCore 67, UMG 65, AppFramework 44. 24 regressed:
  18 other classes' bodies (14 exact elsewhere now), 4 UMG constructors (`UWidget`'s vtable,
  next) and 2 neighbour decisions.
- Seven post-process pass inputs (`tools/engine/layout.py`; ENGINE_DIFFERENCES #31), as before
  4.20 added four for Diaphragm DOF, which the reference does not have. 30,465 engine
  functions placed (30,370 before), 85 more exact, all post-process shaders. 5 regressed:
  shader deleting destructors whose HEAD bodies delete the 11-input sizes (4 are exact
  elsewhere now).

Done (2026-11-29):
- `FBodyInstance`'s members (`tools/engine/layout.py`; ENGINE_DIFFERENCES #30): 0x200 bytes,
  measured from the reference's constructor, destructor, property records and near misses.
  Five bits that 4.20 added are gone, with the code that used them, and two placeholder
  pointers are added. 30,370 engine functions placed (29,771 before), 543 more exact:
  `USplineComponent` +98, `UParticleSystemComponent` +55, `UStaticMeshComponent` and
  `FBodyInstance` +26 each. No regressions.
- Inline delegate storage (`tools/engine/ue_target.py`; ENGINE_DIFFERENCES #29):
  `USE_SMALL_DELEGATES` and `USE_SMALL_MULTICAST_DELEGATES` are 0, as before 4.20's default.
  Measured from `USceneComponent`: the reference's is 0x290 bytes, and its constructor equals
  ours only with both 0. `build.py` writes a definition UBT does not write into the wrapper
  header. 29,771 engine functions placed (27,528 before) and 1,617 more exact: Engine +684,
  Slate +246, AIModule +175, Core +112, UMG +77. 28 regressed (above).
- `FDeferredCleanupInterface` (`tools/engine/layout.py`; ENGINE_DIFFERENCES #28): `FinishCleanup`
  first, deleting the object, then the destructor; `FPendingCleanupObjects` calls it. Every
  shader's vtable has the reference's slot order.
- `compare.py`, each change measured on full runs:
  - a vtable is placed by its own slots before its neighbours (2,512 unique fits right, 9
    wrong);
  - a `??_E` slot holds its weak default `??_G`;
  - two tie-breaks between disagreeing sides: another static of the same function on a held
    slot, and, in `.bss`/`.data`, a nearest neighbour that is another object's kept copy of a
    shared static.

  59 more exact. 6 of the 9 regressions of the `AActor` batch are exact again, and none is
  new; the 3 left are listed above.
- `AActor`'s members (`tools/engine/layout.py`; ENGINE_DIFFERENCES #27):
  - no `OnTakeRadialDamage` and no `bReplayRewindable`;
  - `bNetCheckedInitialPhysicsState` after `RemoteRole`, measured from the reference's property
    records, `SetBit` functions and `AActor::PostNetReceive`.

  `layout.py` now also patches UHT's generated `.gen.cpp` files (keys `Intermediate/...`, with a
  range form). A patched file compiles through an overlay. `compare.py` corroborates a unity
  object's internal static within the entry's own source file where the object's files disagree
  (the reference compiles them in different units). 341 more exact, 9 regressed (6 exact
  again with the changes above).

Done (2026-11-28):
- `FDynamicRHI` (`tools/engine/layout.py`; ENGINE_DIFFERENCES #24): its 15 4.20 virtuals made
  non-virtual with the overrides of the five compiled RHIs. D3D11's and D3D12's are in
  `Private` headers, now mirrored as include roots of their own, their modules' `.cpp` files
  compiled through overlays. The D3D11 vtable has the reference's 202 slots, all 67 placed ones
  where the reference has them. 83 more exact, 1 regressed (above); two former exact
  `_RenderThread` wrappers turn out to be other wrappers' bodies (now credited to them).
- Shader types and shader platforms (`tools/engine/layout.py`; ENGINE_DIFFERENCES #25, #26):
  the uniform buffer declarations are cached per shader platform, as before 4.20
  (`FCachedUniformBufferDeclaration`, `FShaderType`'s member order, the flags of `FShaderType`
  and `FVertexFactoryType`, `CacheUniformBufferIncludes` and `CreateUniformBufferShaderDeclaration`
  taking the platform), and the reference has 28 shader platforms, no Lumin. 82 more exact,
  among them the four `GPUSort.cpp` functions of the batch below; 3 regressed (above).
- Interfaces outside `UObject` (`tools/engine/layout.py`; ENGINE_DIFFERENCES #20–#25): the
  vtables of `FMaterial` (4 virtuals fewer), `FReferenceCollector` (one more), `UAnimInstance`
  (2 fewer) and `FUniqueNetId` (`GetType` not virtual), found with
  `tools/engine/nearmiss.py --survey`. 110 more exact, 4 regressed (`GPUSort.cpp`, exact
  again with the shader types); `FDynamicRHI` and `FVertexFactoryType` measured.

Done (2026-11-27):
- Engine class layouts (`tools/engine/layout.py`): line patches in a mirrored header tree model
  the reference's vtables of `UObject`, `IAssetRegistry`, `FArchive` and eight derived classes,
  and `FArchive`'s missing member. The mirror's path is as long as the reference's source root,
  so mirrored `__FILE__` literals keep the reference's size. 1,890 more exact in two batches
  (52,409 to 53,986, then 54,299). Four former exact matches are relocation-equivalent or unplaced, listed above. A
  first-definer COMDAT rule was tried and dropped (+60, -18).

Done (2026-11-26):
- Engine line numbers (`tools/engine/lines.py`, `overlay.py`): each action compiled again with its
  files renumbered by known offsets finds the `__LINE__` fields of 802 functions; 109 located
  give 132 original line numbers of 58 files, and 42 renumbered files compile through `#line`
  overlays. map.py chooses among folded bodies by evidence; compare.py places vtables whose
  first slot is exact by their known pointers. 314 more exact (25 in renumbered files, 4 by
  known pointers, 285 from remapping with the engine's exact functions known). No regressions.

Done (2026-11-25):
- Bulk engine reconstruction (`tools/engine/`): UBT built from the engine tree and run for UE4Game
  Win64 Shipping (v140, SDK 10.0.10586.0) gives every module's compile actions and UHT's headers;
  all 285 actions of 92 modules compile. 24,461 functions located: 14,855 exact
  (14,855 in the denominator), 9,333 relocation-equivalent.
  compare.py checks bulk entries in a second phase that cannot change other results. No regressions.
- The date and time parsers: `FDateTime::Parse` and `FTimespan::Parse` reconstructed,
  relocation-equivalent (one-character literals). The nine `FString` members they call
  (new Core `Containers/String.cpp`) and five template copies are exact: 14 exact, 13 in
  the denominator. Engine difference #13 (`ParseIntoArray`). No regressions.
- The timespan `From*` natives: all five reconstructed, relocation-equivalent (each names
  its argument with two literal copies that nothing outside it separates). With them
  `TArray<TCHAR>::ResizeGrow` and Core's `FGenericPlatformString::Memcpy` are exact.
  `SetRecovered.h` models 4.20's TSet/TMap layouts; engine difference #12. No regressions.
- The Engine.18 transform copies: `ComposeTransforms`, `GetDirectionUnitVector`,
  `InvertTransform` and `RandomPointInBoundingBox`, out-of-line copies of plain-inline
  `KismetMathLibrary.inl` functions, compiled in the generated unit through
  `unity.py`'s `UNIT_SOURCES`. All 4 exact. `unity_order.py` now reads `FloatZero`'s
  zero-form initializer: Engine.18, UMG.1 and SocialTypes.1 gain 41 constants, 12 of
  Engine.18's initializers are exact. No regressions.
- Transforms and the minimum-area rectangle: 18 hand-written functions, 15 exact, among them
  `FTransform::GetRelativeTransform` (`ConvertTransformToRelative`) and its matrix fallback,
  `FMatrix::Inverse`/`InverseFast`/`RemoveScaling`, `CalcTangents` and the TArray growth copies.
  `TransformVectorized.cpp` compiles through `UnrealMath.cpp` (one Core unity unit).
  `MinimumAreaRectangle` stays partial: 8 padding bytes the protector wrote. No regressions.

Done (2026-11-24):
- Dates, times, colours and rotator helpers: 68 hand-written functions in five units (new:
  `DateTime.cpp`, `Timespan.cpp`, `WindowsPlatformTime.cpp`, `Color.cpp`), 65 exact. Found with
  the new `tools/matching/locate.py`. Data blocks of 64+ bytes may resolve in `.data`. Two
  engine differences (#10 `RotateVector`, #11 `FromMinutes`). No regressions.
- FTransform natives: 9 hand-written functions, all exact. Among them `TLerp` (2,364 bytes),
  `TEase`, `TInterpTo`, `Transform_Determinant`, `IsPointInBoxWithTransform` and
  `GetAzimuthAndElevation`, with `FDualQuat::operator*` and `FMatrix::Determinant`. The
  pooled-constant rule now covers 16-byte `__xmm@` constants by packed loads. No regressions.
- UnrealMath's 24 `GlobalVectorConstants`, defined in header order with their initializers as
  entries (13 exact). With them, 7 more functions are exact: `FRotator::Quaternion`,
  `FMath::RInterpTo`/`RInterpConstantTo`, `FQuat::FindBetweenNormals`/`FindBetweenVectors`,
  `FQuat::SlerpFullPath_NotNormalized` and `FQuat::Squad`. No regressions.
- `FQuat`/`FRotationMatrix`: 23 hand-written functions, all exact. Among them the Core quaternion
  and matrix code, the nine `FRotationMatrix::MakeFrom*` and eight Kismet rotator natives.
  The Kismet unit's 25 dynamic initializers, recovered as entries, resolve its
  `GlobalVectorConstants` and warning-id slots. 11 of them are exact, and the three
  `ReportError_*` leaves are now exact. No regressions.
- Kismet math natives and their Core helpers: 75 hand-written functions, 72 exact (45 in the
  denominator, 27 leaves). `MathDecls.h` is now shared with the UHT world; new evidence for
  `__ImageBase` and a function's own jump-table labels. Engine difference #9
  (`GetRangePct`). No regressions.
- More Core math (`FRotator::Vector`, `FMath::VRand`) and the Kismet wrappers that call them
  (`UKismetMathLibrary::GetForwardVector`, `RandomUnitVector`): 4 exact. Pooled `__real@`
  constants with several scalar-loaded copies now resolve when one copy dominates. Two
  attribute getters also became exact, cause not established (`docs/REVERSE_ENGINEERING.md`,
  "Fifth family"). No regressions.
- Core vector math (`FGenericPlatformMath::Atan2`, `FVector::ToOrientationRotator`,
  `FVector::Rotation`) exact, with new evidence for pooled `__real@` float constants; no
  regressions.
- GameplayAbilities attribute getters generated from their shape (78 of 84; one class's
  `FClassParams` not located): 51 exact, 27 relocation-equivalent, no regressions.
- Thread-safe statics: `SECREL` fields, and three clusters of command-line checks reconstructed
  whole (`FStats`, two D3D12RHI units): 7 exact, 2 singles relocation-equivalent, no regressions.
- First hand-written batch, command-line switch checks: 5 exact (two RHI adapter-vendor
  preferences, `AllowThreadHeartBeat`, two Fortnite switches) and 2 relocation-equivalent on
  pooled literals, no regressions.
- Package statics bracketed by the classes whose `FClassParams` records surround the
  package's `FPackageParams` in `.rdata`: 2 package constructors exact, no regressions.
- 25 native arrays the scanner had dropped (a tie with their shifted reading) are recovered:
  their registrars, 24 `GetPrivateStaticClass` bodies and 2 exec thunks exact, plus 25
  `StaticClass` thunks and 1 accessor outside the denominator, no regressions.
- Section-relative predictions never land on a `.bss`/`.data` slot another symbol is observed
  at: 23 functions exact (8 `StaticEnum`, 6 `StaticStruct`, 9 creators and constructors),
  35 outside the denominator, no regressions.
- Literal copies of 8 bytes or more must be 8-byte aligned, which drops the tails of longer
  wide strings: 130 struct functions exact (`StaticStruct`, registration and
  `StaticRegisterNatives` initializers), no regressions.
- `InternalConstructor<C>` runs: a side whose prediction another unit's instance holds is
  dropped when the sides disagree, and declared-only instances are checked by their inlined
  prologue: 88 `GetPrivateStaticClass` bodies exact, no regressions.
- `StaticEnum` singletons: slot elimination before section-relative, gaps across a unit's
  clusters, and the lower end after any `PrivateStaticClass`: 213 more exact, no regressions.

Done (2026-11-23):
- Record brackets over all three record kinds (creators, enums, structs in one order):
  23 more exact, no regressions.
- Record-bracketed slots for creator statics (the one free slot between the statics of
  the record neighbours): 66 package delegates and 13 creators exact, no regressions.
- Class delegate creators placed in definition order (`ClassDelegates/<Class>.gen.cpp`, by
  `.data` record order): 42 more exact, and the 4 regressions of the batch below recovered.
- 249 more exact from `.bss` statics: creators in `FFunctionParams` record order, rigid
  pairs (`OuterClass`/`PrivateStaticClass`, last creator/`OuterClass`) as tie-breaks, and a
  singleton block's lower end after another unit's closing `PrivateStaticClass`. 4
  regressions (two structs), recovered by the delegate placement above.
- 845 more `GetPrivateStaticClass` bodies: the `InternalConstructor` run follows the
  object's `GetPrivateStaticClass` order, sizes declared-only instances from the reference,
  walks through folded members and accepts checked one-sided predictions (no regressions).
- 1,776 `GetPrivateStaticClass` bodies: ICF-folded `return nullptr` and empty-function
  bodies, and `InternalConstructor<C>` from its class-ordered code run (no regressions).
- 2,329 registrars that waited on package-name literal copies: other code's copies are
  claimed by code references and object layout (2,685 functions exact, no regressions).
- 279 `StaticEnum`s resolved by slot elimination in their unit's singleton block.
- 414 vector-constant initializers added (136 exact, outside the denominator).
- 22 units that span several of the reference's objects are cut into 64 (224 units in all).
  105 functions became exact, with no regressions.
- The 442 creators that waited on `FFunctionParams` records are exact.
- The records are function-local statics, as in the reference. 3,103 `AutoInitialize`
  initializers are exact (`docs/REVERSE_ENGINEERING.md`, "Data layout").

The numbered tasks below predate this queue.

1. Grow corroboration by reconstructing more callers of shared symbols. Candidates are
   `FCommandLine::Set`/`Append` (they reference the arrays and `bIsInitialized`) and other
   `FParse::Param` / `FCommandLine::Get` callers found by masked search over the decrypted image.
2. Resolve per-occurrence literal copies (no `/GF`, and holes are packed with literals from
   earlier in the TU). Either reconstruct the literal sequence of the surrounding Core unity
   TU, or accept the getters as relocation-equivalent.
3. Extend generated-code matching. 18,381 functions share the 47-byte UHT singleton shape.
   The callee and its parameter-record layout identify each kind:
   - 11,742 UFunction creators (`ConstructUFunction` `0x0138CF20`);
   - 3,283 class constructors (`ConstructUClass` `0x0138C5D0`);
   - 2,176 struct constructors (`ConstructUScriptStruct` `0x0138FA20`);
   - 1,094 enum constructors (`ConstructUEnum` `0x0138C910`);
   - 86 package constructors (`ConstructUPackage` `0x0138D3B0`).

   An earlier version of this file swapped the class and struct counts.

   Done:
   - 10,553 creators and 1,031 class constructors;
   - for 1,523 USTRUCTs, the constructor, `StaticStruct`, `NewStructOps` and both
     registration initializers;
   - for 1,094 UENUMs, the constructor, `StaticEnum` (824 plain) and the registration
     initializer.

   See the per-category counts above.

   Next:
   - The 587 structs whose `StaticStruct` inlines the package singleton (their `.gen.cpp`
     follows `<Module>.init.gen.cpp` in the unity file) and the 66 without `StaticStruct`
     (noexport).
   - Module layout model, in place: 224 unity units built from per-item fragments in the
     order recovered from `.CRT$XCU`. They contain all classes (`Classes.gen.h`,
     `IMPLEMENT_CLASS`), structs, enums, package-scope delegates, and package constructors at
     their `init.gen.cpp` position, which opens a unity file. Remaining:
     - the creators of the 11 function tables not attributed to a class;
     - the 7 intrinsic classes;
     - `InternalConstructor<C>` where its code run is blocked.
   - The remaining class constructors and 662 `GetPrivateStaticClass` bodies.
   - Exec thunks (9,193; `docs/REVERSE_ENGINEERING.md`, "Native implementations" and
     "Class vtables"). A thunk with a direct native depends on the native's address, which
     has no evidence independent of the thunk. Thunks of virtual natives can match: 377 do.
     Next:
     - Parameters are decoded (`tools/codegen/uht_props.py`), including `FString`, `TArray`
       of any modelled element type (`ContainersRecovered.h`), `FText` and `TSubclassOf`
       (`TextRecovered.h`) and 17 structs from the 4.20 headers
       (`EngineStructsRecovered.h`), including `FGameplayTagContainer` and
       `FGameplayCueParameters`, `FViewTargetTransitionParams`,
       `FGameplayAbilityActivationInfo`, `FGameplayEventData`, `FPartyReservation`,
       `FAthenaQuickChatActiveEntry` (Fortnite-only, from reflection),
       `FGameplayEffectSpecForRPC`, `FAssetData`, `FTransform` (`TransformRecovered.h`) and
       soft object pointers. Interfaces' thunks are `I<Name>` members (27 native
       interfaces), `FFortItemEntry` and `FFortConversationSentence` (Fortnite-only, from
       reflection and their out-of-line constructors and destructors), `FPointerEvent`
       (the reference's, without `Force`), `FGeometry` and `FSlateBrush` (the reference's,
       without `ResourceHandle`). Byte enums declared as `TEnumAsByte` are recovered from
       the call. 1,569 of the 1,661 virtual-native UFunctions have thunks, and 1,307 of
       their 1,317 addresses match.
     - Direct natives: 206 accessors are reconstructed out of line, with their members
       declared at the reflected offsets (`tools/codegen/uht_accessors.py`). They are:
       - scalar, struct (by value or out parameter), bitfield, `TEnumAsByte` and
         `TSubclassOf` getters and setters;
       - comparisons;
       - null-guarded getters.

       All 206 and their thunks are exact. Out of reach of this method:
       - members that are not reflected (no evidence for their offsets apart from the getter);
       - pointers to Slate (non-UObject) types;
       - enum comparisons (enumerators not declared).

       Larger natives need real reconstruction.
     - Next: `TArray` of enums (3 UFunctions), the 3 thunks whose natives are inlined from
       headers, and `FSlateColor::operator=` (`0x0028ABE0`; register choice differs), which
       would let `GetSmallPreviewImageBrush` and the brush's copy assignment match.
     - Known fragility: a unit's `.rdata` section order changes with header content, so a
       few literal predictions come and go with shim changes (`FKey`'s registrar,
       `FFoliageTypeObject::StaticStruct`).
     - Each unit defines its own `GlobalVectorConstants`, those its `.CRT$XCU`
       initializers name in the reference (131 units; `docs/REVERSE_ENGINEERING.md`,
       "Per-unit vector constants"). The count is level with defining two in every unit.
     - `StaticEnum` layout is stable. It is defined with external linkage, first in its
       unit, in source order. The block's position and order no longer change with
       unrelated code. That cost 19 exact functions, matches the earlier, unstable order
       made by chance or literals it kept in parse order (`docs/REVERSE_ENGINEERING.md`,
       "Enum constructors and `StaticEnum`").
4. Run the IDA export on the decrypted image for call graphs and cross-references.

## Reproduce

```
python tools/matching/fingerprint.py                    # analysis/build-fingerprint.json
python tools/matching/survey.py                         # analysis/plaintext-survey.json
python tools/matching/ingest_dump.py --dump <dump>      # local decrypted image + analysis/decrypted-reference.json
python tools/matching/selftest.py                       # build, compare --check, progress --verify
```
