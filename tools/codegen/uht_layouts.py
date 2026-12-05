"""USTRUCT layouts and dynamic delegate types for Classes.gen.h, from the reference's reflection data.

Every struct a reflected class or struct reaches through its properties (by value, as a TArray
element or as a base struct) is defined once, globally, as UHT's source declares it:

    struct FFortItemQuantityPair : public FBase      // SuperFunc of its FStructParams
    {
        static class UScriptStruct* StaticStruct();  // GENERATED_USTRUCT_BODY
        TArray<FName> SomeNames;  // +0x0, reflected property
        unsigned char Opaque_10[0x8];  // sizeof(FFortItemQuantityPair) = 0x18
    };

SizeOf, AlignOf, the base struct and the properties come from the struct's FStructParams (the
record its Z_Construct_UScriptStruct_* passes to ConstructUScriptStruct). Members are placed by
the same rules as class members (uht_exec.place_properties): at their reflected offsets, typed
where the type is known here, otherwise their name over a byte array of their size, with opaque
arrays over the bytes no reflected property covers. alignas(AlignOf) is written only where the
typed members do not already give the struct its alignment. Structs the shims define
(uht_props.MODELLED_STRUCTS, and every other struct or class a shim header defines) are not
redefined. Definitions follow their dependencies (base struct and by-value members).

A dynamic delegate property names its type through its signature function
(Z_Construct_UDelegateFunction_*, FFunctionParams NameUTF8 "<Name>__DelegateSignature"): the
type is F<Name> with the signature's parameters, as DECLARE_DYNAMIC_[MULTICAST_]DELEGATE_* declares
it, over the delegate shims of DelegateRecovered.h:

    class FOnPlayerDataUpdated : public TBaseDynamicMulticastDelegate<FWeakObjectPtr, void> {};

A signature whose outer is the package is declared at namespace scope; one whose outer is a class
is nested in that class, and only that class and its subclasses use it. A delegate whose
parameter types are not all known here (or would need a new enum declaration) is not declared,
and its properties stay byte arrays.

Usage: imported by tools/codegen/uht_exec.py.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

import uht_accessors
import uht_props
import uht_struct_defaults

ROOT = Path(__file__).resolve().parents[2]
SHIMS = ROOT / "FortniteGameCode" / "Shims" / "FortniteGameCode"
CONSTRUCT_UFUNCTION = None   # located from the first signature that decodes (see _function_record)
DELEGATE_SIZE = (0x10, 8)    # TScriptDelegate<FWeakObjectPtr> and TMulticastScriptDelegate<FWeakObjectPtr>

# Member types declared as themselves besides the generated structs and delegates: every type the
# shims define completely in the generated units, at the reference's size and alignment (verified
# by compiling against the shims), TMap and TSet included (SetRecovered.h). FTransform's
# definition is in every unit (TransformTypeRecovered.h); its default constructor only where the
# unit's vector constants are (TransformRecovered.h).
TEMPLATE_TYPES = {"TArray": (0x10, 8), "TSoftObjectPtr": (0x28, 8), "TWeakObjectPtr": (8, 4),
                  "TSoftClassPtr": (0x28, 8), "TScriptInterface": (0x10, 8), "TLazyObjectPtr": (0x1C, 4),
                  "TMap": (0x50, 8), "TMultiMap": (0x50, 8), "TSet": (0x50, 8), "TSharedPtr": (0x10, 8)}
# What the engine headers declare in a generated struct besides its reflected properties: its
# unreflected members (offset, type, name, header) and its constructor. The thunks that take the
# struct construct and destroy it inline, so these decide their code. ARFilter.h: FARFilter's
# TagsAndValues and the constructor that clears its flags (execGetAssets, execRunAssetsThroughFilter).
# A "header" that is not a file name is the evidence for a member no engine header has: this
# build's own code shows it, and its name is not known (Unreflected_<offset>).
ENGINE_MEMBERS = {"FARFilter": [(0x40, "TMultiMap<FName, TOptional<FString>>", "TagsAndValues", "ARFilter.h")],
                  "FGameplayEffectSpecHandle": [
                      (0x0, "TSharedPtr<FGameplayEffectSpec>", "Data", "GameplayEffectTypes.h"),
                      # sizeof 0x18 here, 0x10 in 4.20: TCppStructOps Copy copies Data, then this byte;
                      # the constructor does not write it
                      (0x10, "uint8", "Unreflected_10",
                       "not in 4.20's GameplayEffectTypes.h; TCppStructOps<FGameplayEffectSpecHandle>::Copy copies one byte here")],
                  "FGameplayAbilitySpec": [
                      (0x78, "TMap<FGameplayTag, float>", "SetByCallerTagMagnitudes", "GameplayAbilitySpec.h")],
                  "FInteractionType": [
                      # the constructor (RVA 0x00B834C0) gives it a weak pointer's INDEX_NONE/0, as
                      # it does RequestingPawn (+0x4) and InteractComponent (+0x14)
                      (0xC, "TWeakObjectPtr<UObject>", "Unreflected_C",
                       "FInteractionType's constructor initializes a weak pointer here")],
                  "FFortAbilityTargetSelectionList": [
                      # TCppStructOps Copy copies 4 bytes here after MaxYawAngleToTarget, and not +0x1C
                      (0x18, "int32", "Unreflected_18",
                       "TCppStructOps<FFortAbilityTargetSelectionList>::Copy copies 4 bytes here")],
                  # sizeof 1 with no reflected property; Construct zeroes the byte, and
                  # ConnectMRMesh returns the struct through a hidden pointer (a non-trivial constructor)
                  "FMRMeshConfiguration": [(0x0, "bool", "bSendVertexColors", "MeshReconstructorBase.h")],
                  # Its only member; TCppStructOps<FEventReply>::Destruct jumps to ~FReply (0x0026AD60)
                  "FEventReply": [(0x0, "FReply", "NativeReply", "SlateWrapperTypes.h")]}
ENGINE_CONSTRUCTORS = {# Components/SlateWrapperTypes.h; execOnHandleAction builds FReply::Unhandled() inline and
                       # moves it into NativeReply (FReply's move constructor, 0x00283630)
                       "FEventReply": ["FEventReply(bool IsHandled = false)",
                                       "\t: NativeReply(IsHandled ? FReply::Handled() : FReply::Unhandled())", "{", "}"],
                       "FARFilter": ["FARFilter()", "{", "\tbRecursivePaths = false;",
                                     "\tbRecursiveClasses = false;", "\tbIncludeOnlyOnDiskAssets = false;", "}"],
                       # Abilities/GameplayAbilityTypes.h
                       "FServerAbilityRPCBatch": ["FServerAbilityRPCBatch()",
                                                  "\t: InputPressed(false), Ended(false), Started(false)", "{", "}"],
                       # GameplayAbilitySpec.h
                       "FGameplayAbilitySpec": ["FGameplayAbilitySpec()",
                                                "\t: Ability(nullptr), Level(1), InputID(INDEX_NONE), SourceObject(nullptr), "
                                                "ActiveCount(0), InputPressed(false), RemoveAfterActivation(false), "
                                                "PendingRemove(false)", "{ }"],
                       # Camera/CameraTypes.h, less 4.20's DesiredFOV (FOV +0x18, OrthoWidth +0x1C
                       # here); execGetCameraView stores (0, 0, 90, 512), WORLD_MAX and 1.3333334.
                       "FMinimalViewInfo": ["FMinimalViewInfo()", "\t: Location(ForceInit)", "\t, Rotation(ForceInit)",
                                            "\t, FOV(90.0f)", "\t, OrthoWidth(512.0f)", "\t, OrthoNearClipPlane(0.0f)",
                                            "\t, OrthoFarClipPlane(2097152.0f)  // WORLD_MAX (EngineDefines.h)",
                                            "\t, AspectRatio(1.33333333f)", "\t, bConstrainAspectRatio(false)",
                                            "\t, bUseFieldOfViewForLOD(true)",
                                            "\t, ProjectionMode((ECameraProjectionMode::Type)0)  // ECameraProjectionMode::Perspective",
                                            "\t, PostProcessBlendWeight(0.0f)",
                                            "\t, OffCenterProjectionOffset(ForceInitToZero)", "{", "}"]}
PLAIN_TYPES = {"FString": (0x10, 8), "FText": (0x18, 8), "FName": (8, 8)}
# Global constants a struct's Construct copies into a member: RVA -> (member type, initializer).
# Their addresses are where exactly matched engine functions read them (compare.py observations
# of 2026-12-05: ?ZeroVector@FVector@@2U1@B in 465 functions, ?ZeroRotator@FRotator@@2U1@B in 50).
KNOWN_GLOBALS = {0x046A1130: ("FVector", "FVector::ZeroVector"),
                 0x046A1140: ("FRotator", "FRotator::ZeroRotator")}
# Shim math types whose default constructor leaves them uninitialized and whose EForceInit
# constructor zeroes them (MathDecls.h, EngineStructsRecovered.h).
FORCE_INIT_TYPES = {"FVector", "FRotator", "FVector2D", "FBox2D",
                    "FVector_NetQuantize10", "FVector_NetQuantizeNormal"}
# Core structs the shims define in every generated unit (MathDecls.h, EngineStructsRecovered.h),
# not in uht_props.MODELLED_STRUCTS, at the reference's SizeOf/AlignOf (verified by compiling).
SHIM_STRUCTS = {"FBox": (28, 4), "FBox2D": (20, 4), "FMatrix": (64, 16), "FPlane": (16, 16), "FQuat": (16, 16),
                "FSoftObjectPath": (24, 8), "FTimespan": (8, 8), "FTransform": (48, 16),
                # EngineStructsRecovered.h: FEventReply's NativeReply (SlateCore Input/Reply.h) and
                # the FIntPoint its TOptional<FIntPoint> holds, as the reflected aggregate
                "FIntPoint": (8, 4), "FReply": (0xB8, 8)}
# Defined by MathDecls.h only under FNGC_CORE_MATH_EXTRAS (at the reference's layout): generated
# here for the other units, inside #if !FNGC_CORE_MATH_EXTRAS, as EngineStructsRecovered.h does FColor.
MATH_EXTRAS = {"FDateTime", "FVector4"}
NOT_IN_EVERY_UNIT: set[str] = set()   # types the shims define in only some generated units


def shim_type_names() -> set[str]:
    """Every struct or class name a shim header or a hand-written source defines (with a body),
    not to be redefined: those definitions carry the UE4.20 members and functions their code uses."""
    out = set()
    hand = [f for f in (ROOT / "FortniteGameCode" / "Source").rglob("*")
            if f.suffix in (".h", ".cpp", ".inl") and "Generated" not in f.parts]
    for h in list(SHIMS.glob("*.h")) + hand:
        for m in re.finditer(r"^\s*(?:__declspec\(align\(\d+\)\)\s+)?(?:struct|class)\s+(?:alignas\(\d+\)\s+)?(F\w+)\b[^;]*$",
                             h.read_text(encoding="utf-8", errors="replace"), re.M):
            out.add(m.group(1))
    return out


def blocked_names() -> set[str]:
    """Struct names the generated header must not define (see shim_type_names)."""
    return shim_type_names() - MATH_EXTRAS


def shim_enum_names() -> set[str]:
    """Enums a shim header or a hand-written source defines (as declared in Classes.gen.h: EFoo,
    or EFoo::Type for a namespaced one), not to be redeclared."""
    out = set()
    hand = [f for f in (ROOT / "FortniteGameCode" / "Source").rglob("*")
            if f.suffix in (".h", ".cpp", ".inl") and "Generated" not in f.parts]
    for h in list(SHIMS.glob("*.h")) + hand:
        t = h.read_text(encoding="utf-8", errors="replace")
        out |= set(re.findall(r"^\s*enum\s+class\s+(E\w+)", t, re.M))
        out |= set(re.findall(r"^\s*enum\s+(?!class\b)(E\w+)", t, re.M))
        for ns in re.findall(r"^\s*namespace\s+(E\w+)", t, re.M):
            out.add(f"{ns}::Type")
    return out


def _cstr(dimg, base: int, va: int) -> str:
    return dimg.read(va - base, 256).split(b"\0")[0].decode()


def _lea_rdx_record(dimg, rva: int) -> int | None:
    """The record a 47-byte UHT singleton passes in rdx (lea rdx, [rip+X]) to its Construct call."""
    code = dimg.read(rva, 0x40)
    i = code.find(b"\x48\x8d\x15")
    if i < 0:
        return None
    return rva + i + 7 + struct.unpack_from("<i", code, i + 3)[0]


def _align_up(v: int, a: int) -> int:
    return (v + a - 1) // a * a


class Layouts:
    def __init__(self, dimg, base: int, md, typenames, ctor_class: dict[int, str], known_enums: dict,
                 class_sup):
        self.dimg, self.base, self.md, self.names = dimg, base, md, typenames
        self.ctor_class, self.known_enums, self.class_sup = ctor_class, known_enums, class_sup
        self.shim_names = blocked_names() | {f"F{n}" for n in uht_props.MODELLED_STRUCTS}
        self.blocked_enums = shim_enum_names() - set(known_enums) - uht_props.MODELLED_ENUMS
        self.interfaces: set[str] = set()       # I<Name> types TScriptInterface members name
        self.structs: dict[int, dict] = {}      # Z_Construct_UScriptStruct RVA -> detail
        self.by_name: dict[str, int] = {}
        self.defined: dict[str, dict] = {}      # generated struct name -> detail (with members)
        self.delegates: dict[int, dict | None] = {}
        self.delegate_names: dict[str, list[int]] = {}   # several only when nested in different classes
        self.stats: dict[str, int] = {}
        # Reference addresses of the out-of-line constructors the header declares without a
        # body: symbol -> [RVA, evidence code] (analysis/uht-class-symbols.json).
        self.struct_ops_symbols: dict[str, list[str]] = {}

    def _stat(self, k: str, n: int = 1) -> None:
        self.stats[k] = self.stats.get(k, 0) + n

    # --- reflection records ---------------------------------------------------------------
    def struct_detail(self, rva: int) -> dict | None:
        if rva in self.structs:
            return self.structs[rva]
        d = None
        info = self.names.structs.get(rva)
        rec = _lea_rdx_record(self.dimg, rva) if info else None
        if rec is not None:
            sup_va, = struct.unpack("<Q", self.dimg.read(rec + 8, 8))
            props_va, nprops = struct.unpack("<Qi", self.dimg.read(rec + 0x38, 12))
            props = uht_props.decode(self.dimg, self.base, props_va, nprops) if 0 < nprops < 4096 else []
            d = {"rva": rva, "name": f"F{info[0]}", "size": info[1], "align": info[2], "rec": rec,
                 "super": (sup_va - self.base) if sup_va else None, "props": props}
        self.structs[rva] = d
        return d

    def delegate_detail(self, rva: int) -> dict | None:
        """F<Name>, its outer class (None: the package) and its FFunctionParams properties."""
        if rva in self.delegates:
            return self.delegates[rva]
        d = None
        rec = _lea_rdx_record(self.dimg, rva)
        if rec is not None:
            outer_va, name_va = struct.unpack("<QQ", self.dimg.read(rec, 16))
            props_va, nprops = struct.unpack("<Qi", self.dimg.read(rec + 0x30, 12))
            try:
                fname = _cstr(self.dimg, self.base, name_va)
            except UnicodeDecodeError:
                fname = ""
            if fname.endswith("__DelegateSignature") and 0 <= nprops < 64:
                d = {"rva": rva, "name": "F" + fname[:-len("__DelegateSignature")],
                     "outer": self.ctor_class.get(outer_va - self.base),
                     "props": uht_props.decode(self.dimg, self.base, props_va, nprops) if nprops else []}
        self.delegates[rva] = d
        return d

    # --- types -----------------------------------------------------------------------------
    def enum_ok(self, ctype: str) -> bool:
        """An enum the header declares already, a shim models, or that no shim or hand-written
        source defines (the header then declares it: form and underlying type only)."""
        e = ctype[len("TEnumAsByte<"):-1] if ctype.startswith("TEnumAsByte<") else ctype
        return (e in self.known_enums or e in uht_props.MODELLED_ENUMS
                or (e in self.names.used_enums and e not in self.blocked_enums))

    def _struct_type(self, va: int) -> str | None:
        if not va:
            return None
        info = self.names.structs.get(va - self.base)
        if info is None:
            return None
        n = f"F{info[0]}"
        if n in NOT_IN_EVERY_UNIT:
            return None
        if uht_props.MODELLED_STRUCTS.get(info[0]) == info[1:] or SHIM_STRUCTS.get(n) == tuple(info[1:]):
            return n
        return n if n in self.defined else None

    def _delegate_type(self, va: int, scope: str | None) -> str | None:
        d = self.delegate_detail(va - self.base) if va else None
        if d is None or not d.get("declared"):
            return None
        if d["outer"] is None:
            return d["name"]
        c = scope
        while c:                       # a nested delegate: its class and the subclasses see it
            if c == d["outer"]:
                return d["name"]
            c = self.class_sup(c)
        return None

    def _handle(self, t: str, va: int) -> str | None:
        """TWeakObjectPtr / TSoftClassPtr (its meta class) / TLazyObjectPtr / TScriptInterface (the
        I<Name> of the interface class) of the class the property record names."""
        c = self.names.classes.get(va - self.base)
        if not c:
            return None
        if t == "Interface":
            if not c.startswith("U"):
                return None
            self.interfaces.add("I" + c[1:])
            return f"TScriptInterface<I{c[1:]}>"
        return {"WeakObject": "TWeakObjectPtr", "SoftClass": "TSoftClassPtr", "LazyObject": "TLazyObjectPtr"}[t] + f"<{c}>"

    def element(self, inner: dict, scope: str | None) -> str | None:
        """C++ type of a TArray or TSet element, or a TMap key or value."""
        e = uht_props.element_type(inner, self.names, self.base)
        if e is not None:
            return None if any(re.search(rf"\b{t}\b", e) for t in NOT_IN_EVERY_UNIT) else e
        t = inner["type"]
        if inner["dim"] != 1:
            return None
        if t == "Struct":
            return self._struct_type(inner["func"])
        if t == "Name":
            return "FName"
        if t in ("WeakObject", "SoftClass", "LazyObject", "Interface") and inner["func"]:
            return self._handle(t, inner["func"])
        if t in ("MulticastDelegate", "Delegate"):
            return self._delegate_type(inner["func"], scope)
        if t in ("Byte", "Enum") and inner["func"]:
            # An enum class element carries its underlying property as its inner record.
            q = uht_props.parameter(dict(inner, flags=0, inner=inner.get("inner", [])), self.names, self.base,
                                    enum_as_byte=True)
            ct = q["decl"].rsplit(" ", 1)[0] if q else None
            return ct if ct and self.enum_ok(ct) else None
        return None

    def ctype(self, p: dict, scope: str | None) -> str | None:
        """The C++ type of one element of property p as UHT's source declares it, or None."""
        t = p["type"]
        if t == "Struct":
            return self._struct_type(p["func"])
        if t == "Array":
            e = self.element(p["inner"][0], scope) if p.get("inner") else None
            return f"TArray<{e}>" if e else None
        if t in ("Map", "Set"):
            es = uht_props.container_elements(p, self.names, self.base, lambda i: self.element(i, scope))
            return f"{'TMap' if t == 'Map' else 'TSet'}<{', '.join(es)}>" if es else None
        if t in ("MulticastDelegate", "Delegate"):
            return self._delegate_type(p["func"], scope)
        if t == "Name":
            return "FName"
        if t in ("WeakObject", "SoftClass", "LazyObject", "Interface") and p["func"]:
            return self._handle(t, p["func"])
        q = uht_props.parameter(dict(p, flags=0, dim=1), self.names, self.base, enum_as_byte=True)
        ct = q["decl"].rsplit(" ", 1)[0] if q else None
        if ct and any(re.search(rf"\b{x}\b", ct) for x in NOT_IN_EVERY_UNIT):
            return None
        return ct

    def layout(self, ctype: str | None) -> tuple[int, int] | None:
        """(size, alignment) of a member type, or None when it is not known here."""
        if not ctype:
            return None
        if ctype in uht_accessors.SCALAR:
            return (uht_accessors.SIZE[uht_accessors.SCALAR[ctype][1]][0],) * 2
        if re.fullmatch(r"[AUI]\w+\*", ctype) or ctype.startswith("TSubclassOf<"):
            return 8, 8
        if ctype.startswith("TEnumAsByte<"):
            return (1, 1) if self.enum_ok(ctype) else None
        if ctype in PLAIN_TYPES:
            return PLAIN_TYPES[ctype]
        t = ctype.split("<", 1)[0]
        if t in TEMPLATE_TYPES and ctype.endswith(">"):
            return TEMPLATE_TYPES[t]
        if ctype in self.defined:
            d = self.defined[ctype]
            return d["size"], d["align"]
        if ctype in self.delegate_names:
            return DELEGATE_SIZE
        if ctype.startswith("F") and ctype[1:] in uht_props.MODELLED_STRUCTS:
            return uht_props.MODELLED_STRUCTS[ctype[1:]]
        if ctype in SHIM_STRUCTS:
            return SHIM_STRUCTS[ctype]
        if self.enum_ok(ctype):
            e = self.names.used_enums.get(ctype) or self.known_enums.get(ctype) or {}
            u = e.get("underlying")
            return (uht_accessors.SIZE[uht_accessors.SCALAR[u][1]][0],) * 2 if u in uht_accessors.SCALAR else None
        return None

    # --- collection ------------------------------------------------------------------------
    def collect(self, roots: list[list[dict]], struct_roots: list[int] = ()) -> None:
        """Every struct and delegate the given property lists reach, recursively, and the structs
        whose Z_Construct_UScriptStruct_* RVAs are given (those with registration fragments)."""
        todo = list(roots) + [[{"type": "Struct", "func": self.base + r, "inner": []} for r in struct_roots]]
        seen_structs: set[int] = set()
        while todo:
            props = todo.pop()
            for p in props:
                for q in [p] + list(p.get("inner") or []):
                    if q["type"] == "Struct" and q["func"]:
                        r = q["func"] - self.base
                        while r and r not in seen_structs:
                            seen_structs.add(r)
                            d = self.struct_detail(r)
                            if d is None:
                                break
                            todo.append(d["props"])
                            r = d["super"]
                    elif q["type"] in ("MulticastDelegate", "Delegate") and q["func"]:
                        d = self.delegate_detail(q["func"] - self.base)
                        if d is not None:
                            todo.append(d["props"])
        names: dict[str, list[int]] = {}
        for r in seen_structs:
            d = self.structs.get(r)
            if d is not None and d["name"] not in self.shim_names and d["name"] not in NOT_IN_EVERY_UNIT:
                names.setdefault(d["name"], []).append(r)
        for n, rs in names.items():
            if len(rs) == 1:
                self.defined[n] = self.structs[rs[0]]
                self.by_name[n] = rs[0]
            else:
                self._stat("structs not defined: name shared by several FStructParams")
        self._stat("structs defined", len(self.defined))

    def declare_delegates(self) -> None:
        """Decide which delegate types are declared: names unique, or nested in different classes,
        whose parameter types are known."""
        by_name: dict[str, list[dict]] = {}
        for d in self.delegates.values():
            if d is not None:
                by_name.setdefault(d["name"], []).append(d)
        taken = set(self.defined) | self.shim_names
        for n, ds in sorted(by_name.items()):
            outers = [d["outer"] for d in ds]
            if n not in taken and len(ds) > 1 and set(outers) == {None}:
                self._declare_shared_delegate(n, sorted(ds, key=lambda d: d["rva"]))
                continue
            if n in taken or (len(ds) > 1 and (None in outers or len(set(outers)) < len(ds))):
                self._stat("delegates not declared: name shared", len(ds))
                continue
            for d in ds:
                self._declare_delegate(n, d)
        self._stat("delegate types declared", sum(len(v) for v in self.delegate_names.values()))

    def _declare_shared_delegate(self, n: str, ds: list[dict]) -> None:
        """Package-scope delegates of one name in several modules: each module's header declares
        its own, so one declaration stands for them all when their signatures agree."""
        for d in ds:
            self._declare_delegate(n, d)
        rvas = self.delegate_names.get(n, [])
        if len(rvas) == len(ds) and len({d["text_params"] for d in ds}) == 1:
            del rvas[1:]
            ds[0]["shared_rvas"] = [d["rva"] for d in ds]
            self._stat("delegate types declared once for several modules", len(ds))
            return
        for d in ds:
            d["declared"] = False
        self.delegate_names.pop(n, None)
        self._stat("delegates not declared: name shared", len(ds))

    def _declare_delegate(self, n: str, d: dict) -> None:
        snapshot = dict(self.names.used_enums)
        params, ret = [], "void"
        ok = True
        for p in d["props"]:
            ct = self.ctype(dict(p, dim=1), d["outer"])
            if ct is None or (ct not in self.defined and ct not in uht_accessors.SCALAR
                              and self.layout(ct) is None and not ct.endswith("*")):
                ok = False
                break
            if p["flags"] & uht_props.CPF_RETURNPARM:
                ret = ct
                continue
            params.append(uht_props._with_qualifiers(p, ct, "").rstrip())
        new_enums = set(self.names.used_enums) - set(snapshot)
        if not ok or new_enums & self.blocked_enums:
            self.names.used_enums.clear()
            self.names.used_enums.update(snapshot)
            self._stat("delegates not declared: a parameter type not known here")
            return
        d["declared"] = True
        d["multicast"] = None
        d["text_params"] = ", ".join(["FWeakObjectPtr", ret] + params)
        self.delegate_names.setdefault(n, []).append(d["rva"])

    def delegate_line(self, d: dict, multicast: bool, indent: str = "") -> str:
        base = "TBaseDynamicMulticastDelegate" if multicast else "TBaseDynamicDelegate"
        return (f"{indent}class {d['name']} : public {base}<{d['text_params']}> {{}};  "
                f"// {d['name'][1:]}__DelegateSignature")

    def delegate_kinds(self, all_props: list[list[dict]]) -> dict[int, bool]:
        """Signature RVA -> multicast, from the properties that use it."""
        out = {}
        for props in all_props:
            for p in props:
                for q in [p] + list(p.get("inner") or []):
                    if q["type"] in ("MulticastDelegate", "Delegate") and q["func"]:
                        out.setdefault(q["func"] - self.base, q["type"] == "MulticastDelegate")
        return out

    # --- struct definitions ----------------------------------------------------------------
    def struct_order(self) -> list[str]:
        deps = {}
        for n, d in self.defined.items():
            ds = set()
            sup = self.structs.get(d["super"]) if d["super"] else None
            if sup and sup["name"] in self.defined:
                ds.add(sup["name"])
            for spec in d.get("members", {}).values():
                if spec[0] == "plain" and spec[1] in self.defined:
                    ds.add(spec[1])
                elif spec[0] == "plain" and spec[1].startswith(("TMap<", "TSet<")):
                    # The set's element storage takes its key's and value's sizes (TSparseArray).
                    ds |= set(re.findall(r"\bF\w+\b", spec[1])) & set(self.defined)
            deps[n] = ds
        out, state = [], {}

        def visit(n):
            if state.get(n) == 2:
                return
            if state.get(n) == 1:
                raise ValueError(f"struct dependency cycle at {n}")
            state[n] = 1
            for m in sorted(deps[n]):
                visit(m)
            state[n] = 2
            out.append(n)

        for n in sorted(deps):
            visit(n)
        return out

    def is_empty(self, d: dict | None) -> bool:
        """A struct without data (sizeof 1, no properties, an empty base or none)."""
        if d is None:
            return True
        sup = self.structs.get(d["super"]) if d["super"] else None
        return d["size"] == 1 and not d["props"] and (d["super"] is None or (sup is not None and self.is_empty(sup)))

    def own_start(self, d: dict) -> int:
        """Where a struct's own members start: after its base, which MSVC lays out in no bytes
        when it is empty (the empty base optimization)."""
        sup = self.structs.get(d["super"]) if d["super"] else None
        if sup is None or not (sup["name"] in self.defined or sup["name"] in self.shim_names):
            return 0
        return 0 if self.is_empty(sup) else sup["size"]

    # --- default member values ----------------------------------------------------------------
    def _scalar(self, ctype: str) -> bool:
        return (ctype in uht_accessors.SCALAR or ctype.endswith("*") or ctype.startswith("TEnumAsByte<")
                or self.enum_ok(ctype))

    def _literal(self, ctype: str, size: int, value: int) -> str | None:
        """value (little-endian bytes of the member) as an initializer of ctype, or None."""
        if ctype.endswith("*"):
            return "nullptr" if value == 0 else None
        if ctype == "bool":
            return {0: "false", 1: "true"}.get(value)
        if ctype in ("float", "double"):
            f = struct.unpack("<f" if size == 4 else "<d", value.to_bytes(size, "little"))[0]
            if f != f or f in (float("inf"), float("-inf")):
                return None
            if size == 4 and abs(f) == 3.4028234663852886e+38:
                # MAX_flt (Math/NumericLimits.h); the shortest round-trip text, 3.4028235e+38,
                # is above FLT_MAX and MSVC rejects it (C2177)
                return ("-" if f < 0 else "") + "3.402823466e+38f"
            for digits in range(1, 18):
                text = f"{f:.{digits}g}"
                try:
                    back = struct.unpack("<f" if size == 4 else "<d",
                                         struct.pack("<f" if size == 4 else "<d", float(text)))[0]
                except OverflowError:       # rounded past FLT_MAX: needs more digits
                    continue
                if back == f:
                    break
            if "." not in text and "e" not in text:
                text += ".0"
            return text + ("f" if size == 4 else "")
        if ctype in uht_accessors.SCALAR:
            signed = ctype.startswith("int")
            if signed and value >= 1 << (8 * size - 1):
                value -= 1 << (8 * size)
            return str(value) + ("ll" if size == 8 and signed else "ull" if size == 8 else
                                 "u" if ctype == "uint32" else "")
        e = ctype[len("TEnumAsByte<"):-1] if ctype.startswith("TEnumAsByte<") else ctype
        return f"({e}){value}"

    def struct_initializers(self, n: str, members: dict) -> dict[int, str] | None:
        """{offset: initializer} for n's members, from the reference's TCppStructOps<n>::Construct
        (uht_struct_defaults.py). None when the constructor is not plain stores or a store does
        not fall on a member this header can initialize; {} when no member needs one (no store,
        or only the zeroing a member type's own constructor does)."""
        d = self.defined[n]
        rec = d.get("rec")
        if rec is None:
            return None
        calls: dict[int, int] = {}
        copies: dict[int, tuple[int, int]] = {}
        stores = uht_struct_defaults.construct_stores(self.dimg, self.base, rec, calls, copies)
        if stores is None:
            self._stat("struct defaults: constructor not decoded")
            return None
        written = uht_struct_defaults.byte_map(stores)
        # Copies from a global constant: each must fill one typed member of the global's type
        # whole, piece by piece from the start of a KNOWN_GLOBALS entry.
        copied: dict[int, str] = {}
        for off, spec in members.items():
            mine = sorted((k, v) for k, v in copies.items() if off <= k < off + (spec[3] if spec[0] != "bits" else spec[1]))
            if not mine:
                continue
            src = mine[0][1][1] - (mine[0][0] - off)
            known = KNOWN_GLOBALS.get(src)
            if not (spec[0] == "plain" and known and known[0] == spec[1]
                    and all(addr - src == k - off for k, (_, addr) in mine)
                    and sorted(o for k, (sz, _) in mine for o in range(k, k + sz)) == list(range(off, off + spec[3]))
                    and not any(off <= k < off + spec[3] for k in written)):
                self._stat("struct defaults: a copy that is not a known global's")
                return None
            copied[off] = known[1]
        if set(copies) - {k for off in copied for k in copies if off <= k < off + members[off][3]}:
            self._stat("struct defaults: a copy outside the members")
            return None
        if copied:
            self._stat("struct defaults: members copied from a global")
        # A call constructs a member out of line (FText's constructor): it must start a typed
        # non-scalar member, and no store may touch that member's bytes.
        for off in calls:
            spec = members.get(off)
            if not (spec and spec[0] == "plain" and not self._scalar(spec[1]) and "[" not in spec[2]
                    and not any(off <= k < off + spec[3] for k in written)):
                self._stat("struct defaults: a call that is not a member's constructor")
                return None
        if not written:
            return dict(copied)
        lo = self.own_start(d)
        if any(off < lo for off in written):
            self._stat("struct defaults: stores into the base struct")
            return None
        out, covered = dict(copied), set()
        for off, spec in members.items():
            # An engine-declared scalar takes its default from Construct like a reflected one
            # (MeshReconstructorBase.h: `bool bSendVertexColors = false;`).
            if spec[0] == "bytes" or (spec[0] == "engine" and not self._scalar(spec[1])):
                if any(off <= k < off + spec[3] for k in written):
                    return None
                continue
            if spec[0] == "bits":
                if any(off <= k < off + spec[1] for k in written):
                    self._stat("struct defaults: a bitfield is written")
                    return None
                continue
            size = spec[3]
            if "[" in spec[2] and any(off <= k < off + size for k in written):
                self._stat("struct defaults: a static array is written")
                return None
            mine = [written.get(off + k) for k in range(size)]
            covered |= {off + k for k in range(size)}
            if all(b is None for b in mine):
                continue
            if any(b is None for b in mine):
                self._stat("struct defaults: a member partly written")
                return None
            value = int.from_bytes(bytes(mine), "little")
            if self._scalar(spec[1]):
                lit = self._literal(spec[1], size, value)
                if lit is None:
                    self._stat("struct defaults: a value with no literal")
                    return None
                out[off] = lit
            elif value == 0 and spec[1] in FORCE_INIT_TYPES:
                # Its default constructor writes nothing (Math/Vector.h `FVector() {}`): the zeroes
                # are the struct's own, `Location(ForceInit)` as the engine writes it.
                out[off] = f"{spec[1]}(ForceInit)"
            elif value != 0:
                # A non-scalar member: only its own constructor's zeroing is accepted.
                self._stat("struct defaults: a non-scalar member written non-zero")
                return None
        if set(written) - covered:
            self._stat("struct defaults: a store outside the members")
            return None
        return out

    def natural_align(self, n: str) -> int:
        """n's alignment without alignas: its widest typed member, or its base's alignment."""
        d = self.defined[n]
        sup = self.structs.get(d["super"]) if d["super"] else None
        sup_name = sup["name"] if sup and (sup["name"] in self.defined or sup["name"] in self.shim_names) else None
        members = dict(d.get("members", {}))
        for off, ct, name, header in ENGINE_MEMBERS.get(n, []):
            if off not in members and self.layout(ct):
                members[off] = ("engine", ct, name, self.layout(ct)[0], header)
        return max([self.layout(s[1])[1] for s in members.values()
                    if s[0] in ("plain", "engine") and self.layout(s[1])]
                   + [s[1] for s in members.values() if s[0] == "bits"]
                   + [sup["align"] if sup_name else 1] + [1])

    def out_of_line_constructor(self, n: str, members: dict, sup: dict | None) -> int | None:
        """The RVA of n's default constructor when the reference never inlines it: Construct is
        only `jmp S::S` (uht_struct_defaults.construct_tailcall). Declared and left undefined,
        so every `S x;` calls it as the original does. Not when the jump is the constructor of
        what sits at n's first byte (the base struct, or a struct member at the own start):
        n's own implicit constructor would be that call, inlined."""
        rec = self.defined[n].get("rec")
        if rec is None or n in self.shim_names:
            return None
        target = uht_struct_defaults.construct_tailcall(self.dimg, self.base, rec)
        if target is None:
            return None
        first = [sup] if sup else []
        spec = members.get(self.own_start(self.defined[n]))
        if spec and spec[0] == "plain" and spec[1] in self.defined:
            first.append(self.defined[spec[1]])
        for f in first:
            frec = f.get("rec") if f else None
            ft = uht_struct_defaults.construct_tailcall(self.dimg, self.base, frec) if frec is not None else None
            if ft is not None and ft == target:
                return None
        return target

    def struct_text(self, n: str) -> str:
        d = self.defined[n]
        sup = self.structs.get(d["super"]) if d["super"] else None
        sup_name = sup["name"] if sup and (sup["name"] in self.defined or sup["name"] in self.shim_names) else None
        lo = self.own_start(d)
        members = dict(d.get("members", {}))
        for off, ct, name, header in ENGINE_MEMBERS.get(n, []):
            if off not in members and self.layout(ct):
                members[off] = ("engine", ct, name, self.layout(ct)[0], header)
        natural = self.natural_align(n)
        inits = {} if n in ENGINE_CONSTRUCTORS else (self.struct_initializers(n, members) or {})
        if inits:
            self._stat("struct defaults: structs with member initializers")
            self._stat("struct defaults: member initializers", len(inits))
        head = f"struct {'alignas(%d) ' % d['align'] if natural < d['align'] else ''}{n}"
        head += f" : public {sup_name}" if sup_name else ""
        body = ["\tstatic class UScriptStruct* StaticStruct();  // GENERATED_USTRUCT_BODY"]
        cursor = lo
        for off in sorted(members):
            spec = members[off]
            msize = spec[3] if spec[0] in ("plain", "bytes", "engine") else spec[1]
            # Alignment padding is left to the compiler, as UHT's source does: a byte array would
            # be a /GS buffer, and every function with the struct as a local would get a cookie.
            malign = (self.layout(spec[1])[1] if spec[0] in ("plain", "engine") and self.layout(spec[1])
                      else spec[1] if spec[0] == "bits" else 1)
            if off > cursor and not (off - cursor < malign and _align_up(cursor, malign) == off):
                body.append(f"\tunsigned char Opaque_{cursor:X}[0x{off - cursor:X}];")
            if spec[0] == "bytes":
                body.append(f"\tunsigned char {spec[2]}[0x{spec[3]:X}];  // +0x{off:X}, reflected property ({spec[1]})")
            elif spec[0] == "plain":
                init = f" = {inits[off]}" if off in inits else ""
                body.append(f"\t{spec[1]} {spec[2]}{init};  // +0x{off:X}, reflected property")
            elif spec[0] == "engine":
                why = f"UE4.20 {spec[4]} declares it" if spec[4].endswith(".h") else spec[4]
                init = f" = {inits[off]}" if off in inits else ""
                body.append(f"\t{spec[1]} {spec[2]}{init};  // +0x{off:X}, not reflected; {why}")
            else:
                unit = "uint8" if spec[1] == 1 else "uint32"
                bit = 0
                for b, bname in sorted(spec[2].items()):
                    if b > bit:
                        body.append(f"\t{unit} : {b - bit};")
                    body.append(f"\t{unit} {bname} : 1;  // +0x{off:X} bit {b}, reflected property")
                    bit = b + 1
                if bit < 8 * spec[1]:
                    body.append(f"\t{unit} : {8 * spec[1] - bit};")
            cursor = off + msize
        # An alignas struct keeps its tail as bytes: MSVC lays a derived struct's first members
        # into the padding alignas adds (FFortPartyRepState on FPartyState: 0x98 -> 0x90).
        if (d["size"] > cursor and members and d["size"] - cursor < d["align"] and natural >= d["align"]
                and _align_up(cursor, d["align"]) == d["size"]):
            body.append(f"\t// sizeof({n}) = 0x{d['size']:X} (tail padding)")
        elif d["size"] > cursor and not (cursor == lo == 0 and d["size"] == 1 and not members):
            body.append(f"\tunsigned char Opaque_{cursor:X}[0x{d['size'] - cursor:X}];  // sizeof({n}) = 0x{d['size']:X}")
        elif d["size"] == 1 and not members and lo == 0:
            body.append(f"\t// sizeof({n}) = 0x1 (no members)")
        if n in ENGINE_CONSTRUCTORS:
            body += [""] + ["\t" + line for line in ENGINE_CONSTRUCTORS[n]]
        elif (ctor := self.out_of_line_constructor(n, members, sup)) is not None:
            self._stat("struct defaults: out-of-line default constructors declared")
            body += ["", f"\t{n}();  // out of line: TCppStructOps<{n}>::Construct calls it (RVA 0x{ctor:08X})"]
            # No body is compiled here: callers' relocations to it resolve through this record.
            self.struct_ops_symbols[f"??0{n}@@QEAA@XZ"] = [f"0x{ctor:08X}", "struct-ops-construct"]
        text = head + "\n{\n" + "\n".join(body) + "\n};\n"
        if n in MATH_EXTRAS:
            text = ("#if !FNGC_CORE_MATH_EXTRAS   // MathDecls.h defines it in Core's math units\n"
                    + text + "#endif\n")
        return text
