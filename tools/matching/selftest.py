"""Regression tests for the matching tools.

Part 1 needs nothing proprietary: synthetic unwind records and prologues.
Part 2 runs only when the reference EXE and built objects are present. It
re-verifies the manifest (compare.py --check) and the progress image
(generate.py --verify).

Usage: python tools/matching/selftest.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pe import DEFAULT_REFERENCE, REPO_ROOT  # noqa: E402
from unwind import parse_unwind, verify_prologue  # noqa: E402


class FakeImage:
    def __init__(self, blobs: dict[int, bytes]):
        self.blobs = blobs

    def read(self, rva: int, n: int) -> bytes:
        for base, b in self.blobs.items():
            if base <= rva and rva + n <= base + len(b):
                return b[rva - base:rva - base + n]
        raise ValueError("unmapped")

    def u32(self, rva: int) -> int:
        return int.from_bytes(self.read(rva, 4), "little")


def test_unwind() -> None:
    # push rbp; sub rsp,0x20; mov rbp,rdx  (a funclet prologue)
    code = bytes.fromhex("4055 4883ec20 488bea") + b"\xcc" * 8
    # UNWIND_INFO v1, no flags, prolog 6, 2 codes: (6, ALLOC_SMALL 0x20), (2, PUSH_NONVOL rbp)
    ui = bytes([0x01, 0x06, 0x02, 0x00, 0x06, 0x32, 0x02, 0x50])
    img = FakeImage({0x1000: code, 0x2000: ui})
    info = parse_unwind(img, 0x2000)
    assert [c.op for c in info.codes] == [2, 0] and info.codes[0].value == 0x20
    assert verify_prologue(img, 0x1000, info)[0] == "verified"
    # Same record against random bytes must not verify.
    img2 = FakeImage({0x1000: bytes.fromhex("d6a76744 5edd0c47 6662"), 0x2000: ui})
    assert verify_prologue(img2, 0x1000, info)[0] != "verified"
    # Wrong allocation size must be reported as a mismatch.
    img3 = FakeImage({0x1000: bytes.fromhex("4055 4883ec28 488bea"), 0x2000: ui})
    assert verify_prologue(img3, 0x1000, info)[0] == "mismatch"
    # mov [rsp+8],rbx; push rdi; sub rsp,0x20 -- small decimal displacement in capstone output
    code4 = bytes.fromhex("48895c2408 57 4883ec20")
    ui4 = bytes([0x01, 0x0A, 0x04, 0x00, 0x0A, 0x34, 0x06, 0x00, 0x0A, 0x32, 0x06, 0x70])
    img4 = FakeImage({0x1000: code4, 0x2000: ui4})
    assert verify_prologue(img4, 0x1000, parse_unwind(img4, 0x2000))[0] == "verified"
    print("unwind: ok")


def test_native_array_runs() -> None:
    """A native array right after a function pointer ties with its shifted link reading."""
    sys.path.insert(0, str(REPO_ROOT / "tools" / "analysis"))
    from reflection import keep_runs
    native = [[0x100, 0x110, 0x120]]                 # three (name, exec) pairs
    shifted = [[0xF8, 0x108, 0x118]]                  # read 8 bytes off: the same length
    assert keep_runs(native, shifted) == []           # strict rule: neither kind wins
    assert keep_runs(native, shifted, tie=lambda r: False) == native   # rivals are not all creators
    assert keep_runs(native, shifted, tie=lambda r: True) == []        # a real link array wins
    assert keep_runs(native, [[0x108, 0x118]]) == native               # one entry shorter: kept
    assert keep_runs([[0x108, 0x118]], native, tie=lambda r: False) == []
    print("native array runs: ok")


def test_literals() -> None:
    from symbols_auto import _string_literal
    wide = "d3ddebug".encode("utf-16le") + b"\0\0" + b"\0" * 6
    assert _string_literal(wide) == "d3ddebug".encode("utf-16le") + b"\0\0"
    assert _string_literal(b"abc\0\0\0\0\0") == b"abc\0"
    assert _string_literal(bytes.fromhex("78ae0a776ff2ba4d")) is None  # GUID bytes are not a literal
    from symbols_auto import literal_hits
    w = "Entry".encode("utf-16le") + b"\0\0"                  # 12 bytes: 8-byte aligned copies only
    hay = b"idxxxxx\0" + w + b"\0" * 4 + w + "Big".encode("utf-16le") + w
    # After a narrow string and after NULs, 8-byte aligned, both count. The tail of the wide
    # "BigEntry" at 0x102A is not a copy: MSVC aligns every literal of 8 bytes or more to 8.
    assert literal_hits(w, hay, 0x1000) == [0x1008, 0x1018], literal_hits(w, hay, 0x1000)
    # A wide tail that happens to be 8-byte aligned still counts (indistinguishable).
    assert literal_hits(w, "Bigg".encode("utf-16le") + w, 0x2000) == [0x2008]
    s = "ab".encode("utf-16le") + b"\0\0"                     # 6 bytes: character-width aligned
    assert literal_hits(s, b"\0\0" + s, 0x3000) == [0x3002]
    assert literal_hits(b"dx\0", b"\0idx\0\0dx\0", 0) == [6]  # a narrow suffix is not a start
    print("literals: ok")


def run(*args: str) -> None:
    r = subprocess.run([sys.executable, *args], cwd=REPO_ROOT, capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    if r.returncode:
        sys.stderr.write(r.stderr)
        raise SystemExit(f"FAILED: {' '.join(args)}")


def test_leave_one_out() -> None:
    from compare import Resolver
    r = Resolver.__new__(Resolver)
    # symbol key -> {observed RVA: {observing manifest entries}}
    r.observations = {"?F@@YAXXZ": {0x1000: {1}}, "?G@@YAXXZ": {0x2000: {1}, 0x3000: {2}}}
    r.entry_names = {1: "A", 2: "B"}
    assert r._observed("?F@@YAXXZ", exclude=1)[0] == set()                # never self-corroborated
    assert r._observed("?F@@YAXXZ", exclude=2)[0] == {0x1000}
    assert r._observed("?G@@YAXXZ", exclude=None)[0] == {0x2000, 0x3000}  # conflict is visible
    assert r._observed("?G@@YAXXZ", exclude=2)[0] == {0x2000}             # leave-one-out drops B
    # A unity object's internal static seen at two addresses (the reference compiles its .cpp
    # files in different units): only observations from the entry's own source file count.
    from types import SimpleNamespace as NS
    name = "?FloatZero@GlobalVectorConstants@@3T__m128@@B"
    sym = NS(name=name, section=1, value=0, storage=3)
    obj = NS(symbol=lambda n: sym if n == name else None)
    key = ("U.obj", name)
    r.functions, r.known, r.data_cache = {}, {}, {key: []}
    r.observations = {key: {0x5000: {3, 4}, 0x6000: {5}}}
    r.entry_names.update({3: "A1", 4: "A2", 5: "B1"})
    r.entry_sources = {3: "A.cpp", 4: "A.cpp", 5: "B.cpp", 6: "A.cpp", 7: "C.cpp"}
    got = r.resolve(obj, "U.obj", name, exclude=3)                         # A2 agrees, B1 does not
    assert [a for a, _ in got] == [0x5000] and "same source file" in got[0][1], got
    assert [a for a, _ in r.resolve(obj, "U.obj", name, exclude=6)] == [0x5000]
    assert r.resolve(obj, "U.obj", name, exclude=7) == []                  # no observer in C.cpp
    r.entry_sources[5] = "A.cpp"
    assert r.resolve(obj, "U.obj", name, exclude=6) == []                  # the file itself disagrees
    print("leave-one-out: ok")


def test_literal_elimination() -> None:
    """A literal with N copies resolves only when the other N-1 are used by other functions."""
    from types import SimpleNamespace as NS
    from compare import Resolver
    lit = "Entry".encode("utf-16le") + b"\0\0"
    sym = NS(name="$SG1", section=1, value=0, storage=3)
    obj = NS(symbols=[sym], sections=[NS(name=".rdata", data=lit, chars=0x40000040, relocs=[])],
             symbol=lambda name: sym if name == "$SG1" else None, data_layout=lambda: {})
    r = Resolver.__new__(Resolver)
    r.functions, r.known, r.data_cache, r.data_notes, r._literal_copies, r._groups = {}, {}, {}, {}, {}, {}
    r._unobserved, r._literal_copy_sets, r.entry_addrs = {}, {}, {}
    r.hay_rva, r.hay = 0x1000, b"\0" * 8 + lit + b"\0" * 4 + lit + b"\0" * 4 + lit
    copies = [0x1008, 0x1018, 0x1028]                                    # 8-byte aligned copies
    r.entry_names, r.observations = {1: "A", 2: "B", 3: "T"}, {}
    r.by_addr = {copies[0]: {"$SGx": {1}}}
    assert r.resolve(obj, "o", "$SG1", exclude=3) == []                  # two copies still free
    r.by_addr[copies[2]] = {"??_C@lit": {2}}
    r.entry_addrs = {1: {copies[0]}, 2: {copies[2]}}
    r._unobserved = {}   # observations changed: a new pass
    got = r.resolve(obj, "o", "$SG1", exclude=3)
    assert [g[0] for g in got] == [copies[1]] and "elimination" in got[0][1], got
    assert r.resolve(obj, "o", "$SG1", exclude=2) == []                  # B's own copy is not evidence for B
    # Unobserved copies are claimed by evidence of other ownership. One inside another object's
    # observed literal range belongs to that object; one a `lea` in the reference targets belongs
    # to that code. Either leaves a single free copy.
    r.by_addr, r.entry_addrs, r._unobserved = {copies[0]: {"$SGx": {1}}}, {1: {copies[0]}}, {}
    r.observations = {("p", "$SG7"): {0x1017: {4}}, ("p", "$SG8"): {0x1020: {4}}}
    r._sg_ranges = None
    got = r.resolve(obj, "o", "$SG1", exclude=3)
    assert [g[0] for g in got] == [copies[2]], got
    assert r._inside_other_object(copies[1], "o") and not r._inside_other_object(copies[1], "p")
    r.observations, r._sg_ranges, r._unobserved = {}, None, {}
    r.img, r._xrefs = NS(), {copies[2] + 2: [0x500]}   # one lea, to TEXT("ntry"): one character in
    r.entry_ranges = {3: (0x400, 0x480)}
    got = r.resolve(obj, "o", "$SG1", exclude=3)
    assert [g[0] for g in got] == [copies[1]], got
    r.data_cache, r._unobserved = {}, {}
    r._xrefs = {copies[2]: [0x440]}   # the entry under test's own use claims nothing
    assert r.resolve(obj, "o", "$SG1", exclude=3) == []
    r.data_cache, r._unobserved = {}, {}
    r._xrefs = {copies[2]: [0x500, 0x600]}   # a pooled copy claims nothing
    assert r.resolve(obj, "o", "$SG1", exclude=3) == []
    # A copy with another object's observed literal between it and this object's own observed
    # literals is not this object's: it claims copies[2], leaving copies[1]. The entry under
    # test's own observations do not place the block.
    r._xrefs, r.data_cache, r._unobserved, r._sg_ranges, r._sg_sorted = {}, {}, {}, None, None
    r.observations = {("o", "$SG2"): {0x1010: {5}}, ("p", "$SG9"): {0x1020: {4}}}
    got = r.resolve(obj, "o", "$SG1", exclude=3)
    assert [g[0] for g in got] == [copies[1]], got
    r.data_cache, r._unobserved, r._sg_ranges, r._sg_sorted = {}, {}, None, None
    r.observations = {("o", "$SG2"): {0x1010: {3}}, ("p", "$SG9"): {0x1020: {4}}}
    assert r.resolve(obj, "o", "$SG1", exclude=3) == []
    print("literal elimination: ok")


def test_exec_thunks() -> None:
    """UHT CppImplName rules and the thunk walker on a hand-assembled validated-RPC thunk."""
    sys.path.insert(0, str(REPO_ROOT / "tools" / "analysis"))
    import capstone
    import natives as N
    net = N.FUNC_NATIVE | N.FUNC_NET
    assert N.impl_names("ServerFoo", net | N.FUNC_NETVALIDATE) == ("ServerFoo_Implementation", "ServerFoo_Validate")
    assert N.impl_names("ClientBar", net) == ("ClientBar_Implementation", None)
    assert N.impl_names("Resp", net | N.FUNC_NETRESPONSE) == ("Resp", None)
    assert N.impl_names("OnHit", N.FUNC_NATIVE | N.FUNC_BLUEPRINTEVENT | 0x800) == ("OnHit_Implementation", None)
    assert N.impl_names("GetX", N.FUNC_NATIVE) == ("GetX", None)
    code = bytes.fromhex(
        "488b4220" "4533c0" "4885c0" "488bd9" "410f95c0" "4c03c0" "4c894220"  # P_FINISH, rbx = Context
        "488b01" "ff9020060000"                                            # Context->vtbl[0x620] (_Validate)
        "84c0" "750d"                                                      # valid: skip the failure path
        "488d0d00000000" "5b" "e900100000"                                 # failure path pops rbx, tail-jumps out
        "488b03" "488bcb" "ffa028060000")                                  # Context->vtbl[0x628] (_Implementation)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    t = N.Thunk(md, FakeImage({0x1000: code}), 0x1000, 0x1000 + len(code))
    assert t.finish == 0x1000 + 20, t.finish
    got = [(c["kind"], c.get("offset", c.get("target"))) for c in t.calls]
    # The failure path's pop must not leak into the branch target: the last call is still virtual.
    assert got == [("virtual", 0x620), ("direct", 0x1000 + 50 + 0x1000), ("virtual", 0x628)], got
    print("exec thunks: ok")


def test_uht_parameters() -> None:
    """UHT 4.20 ExportFunctionThunk / ExportCppDeclaration text for synthetic property records."""
    sys.path.insert(0, str(REPO_ROOT / "tools" / "codegen"))
    import uht_props as P
    base = 0x140000000
    names = P.Names({0x100: "AActor"}, {0x200: {"name": "EMode", "form": P.ENUM_CLASS, "cpp": "EMode"},
                                        0x300: {"name": "ERes", "form": P.ENUM_NAMESPACED, "cpp": "ERes::Type"}},
                    {0x400: ("Vector", 12, 4)})

    def rec(t, name, flags, func=0, inner=()):
        return {"type": t, "name": name, "flags": flags | 0x80, "dim": 1, "func": base + func if func else 0,
                "bool": (1, 1), "inner": [{"type": x} for x in inner]}

    out, const, ref = P.CPF_OUTPARM, P.CPF_CONSTPARM, P.CPF_REFERENCEPARM
    t = P.parameter(rec("Bool", "bEnable", 0), names, base)
    assert (t["decl"], t["line"], t["arg"]) == ("bool bEnable", "P_GET_UBOOL(Z_Param_bEnable);", "Z_Param_bEnable"), t
    t = P.parameter(rec("Int", "Count", out), names, base)
    assert (t["decl"], t["line"], t["arg"]) == ("int32& Count", "P_GET_PROPERTY_REF(UIntProperty,Z_Param_Out_Count);",
                                                "Z_Param_Out_Count"), t
    t = P.parameter(rec("Object", "Target", const, 0x100), names, base)
    assert (t["decl"], t["line"]) == ("const AActor* Target", "P_GET_OBJECT(AActor,Z_Param_Target);"), t
    t = P.parameter(rec("Struct", "Loc", const | out | ref, 0x400), names, base)    # const FVector&
    assert (t["decl"], t["line"]) == ("FVector const& Loc", "P_GET_STRUCT_REF(FVector,Z_Param_Out_Loc);"), t
    t = P.parameter(rec("Enum", "Mode", out, 0x200, ("Byte",)), names, base)
    assert (t["decl"], t["line"], t["arg"]) == ("EMode& Mode", "P_GET_ENUM_REF(EMode,Z_Param_Out_Mode);",
                                                "(EMode&)(Z_Param_Out_Mode)"), t
    t = P.parameter(rec("Byte", "Result", 0, 0x300), names, base)                 # by value: the raw enum
    assert (t["decl"], t["arg"]) == ("ERes::Type Result", "ERes::Type(Z_Param_Result)"), t
    t = P.parameter(rec("Byte", "Result", out | P.CPF_RETURNPARM, 0x300), names, base)
    assert (t["ret"], t["store"]) == ("ERes::Type", "TEnumAsByte<ERes::Type>"), t
    # Declared as TEnumAsByte by the programmer (uht_exec.byte_enum_form): same thunk text.
    t = P.parameter(rec("Byte", "Result", 0, 0x300), names, base, enum_as_byte=True)
    assert (t["decl"], t["arg"]) == ("TEnumAsByte<ERes::Type> Result", "ERes::Type(Z_Param_Result)"), t
    t = P.parameter(rec("Byte", "Result", out | P.CPF_RETURNPARM, 0x300), names, base, enum_as_byte=True)
    assert (t["ret"], t["store"]) == ("TEnumAsByte<ERes::Type>", "TEnumAsByte<ERes::Type>"), t
    assert P.byte_enums([rec("Byte", "A", 0, 0x300), rec("Byte", "B", out | P.CPF_RETURNPARM, 0x300),
                         rec("Byte", "C", 0, 0x200), rec("Byte", "D", out, 0x300)], names, base) == (1, True)
    t = P.parameter(rec("Str", "Text", 0), names, base)                              # by value
    assert (t["decl"], t["line"]) == ("FString Text", "P_GET_PROPERTY(UStrProperty,Z_Param_Text);"), t
    t = P.parameter(rec("Str", "Out", out), names, base)
    assert (t["decl"], t["line"]) == ("FString& Out", "P_GET_PROPERTY_REF(UStrProperty,Z_Param_Out_Out);"), t

    def arr(name, flags, inner):
        r = rec("Array", name, flags)
        r["inner"] = [dict(inner, dim=1)]
        return r
    t = P.parameter(arr("Actors", out, {"type": "Object", "flags": 0, "func": base + 0x100}), names, base)
    assert (t["decl"], t["line"]) == ("TArray<AActor*>& Actors", "P_GET_TARRAY_REF(AActor*,Z_Param_Out_Actors);"), t
    t = P.parameter(arr("Locs", const | out | ref, {"type": "Struct", "flags": 0, "func": base + 0x400}), names, base)
    assert t["decl"] == "TArray<FVector> const& Locs", t
    t = P.parameter(arr("Names", 0, {"type": "Str", "flags": 0, "func": 0}), names, base)
    assert t["line"] == "P_GET_TARRAY(FString,Z_Param_Names);", t           # non-trivial elements (MemoryOps.h)
    names.structs[0x500] = ("HitResult", 136, 8)                     # user-defined copy (FWeakObjectPtr)
    t = P.parameter(arr("Hits", 0, {"type": "Struct", "flags": 0, "func": base + 0x500}), names, base)
    assert t["decl"] == "TArray<FHitResult> Hits", t
    t = P.parameter(rec("Struct", "Hit", const | out | ref, 0x500), names, base)
    assert t["decl"] == "FHitResult const& Hit", t
    names.structs[0x600] = ("HitResult", 136, 4)                     # FStructParams disagree: not used
    assert P.parameter(rec("Struct", "Hit", const | out | ref, 0x600), names, base) is None
    names.structs[0x700] = ("GameplayCueParameters", 184, 8)
    t = P.parameter(rec("Struct", "Parameters", const | out | ref, 0x700), names, base)
    assert (t["decl"], t["line"]) == ("FGameplayCueParameters const& Parameters",
                                      "P_GET_STRUCT_REF(FGameplayCueParameters,Z_Param_Out_Parameters);"), t
    names.structs[0x900] = ("Transform", 48, 16)
    t = P.parameter(rec("Struct", "SpawnTransform", const | out | ref, 0x900), names, base)
    assert (t["decl"], t["line"]) == ("FTransform const& SpawnTransform",
                                      "P_GET_STRUCT_REF(FTransform,Z_Param_Out_SpawnTransform);"), t
    names.structs[0x800] = ("GameplayTagContainer", 32, 8)           # TArray members: no TArray element
    assert P.parameter(arr("Tags", 0, {"type": "Struct", "flags": 0, "func": base + 0x800}), names, base)["decl"] == \
        "TArray<FGameplayTagContainer> Tags"
    names.classes[0xB00] = "UTexture2D"
    t = P.parameter(rec("SoftObject", "Image", 0x0004000000000580, 0xB00), names, base)   # a return value
    assert (t["ret"], t["store"]) == ("TSoftObjectPtr<UTexture2D>", "TSoftObjectPtr<UTexture2D>"), t
    t = P.parameter(rec("SoftObject", "Asset", 0x0004000000000180, 0xB00), names, base)
    assert (t["decl"], t["line"]) == ("TSoftObjectPtr<UTexture2D>& Asset",
                                      "P_GET_SOFTOBJECT_REF(TSoftObjectPtr<UTexture2D>,Z_Param_Out_Asset);"), t
    t = P.parameter(arr("Assets", 0x180, {"type": "SoftObject", "flags": 0, "func": base + 0xB00}), names, base)
    assert t["line"] == "P_GET_TARRAY_REF(TSoftObjectPtr<UTexture2D>,Z_Param_Out_Assets);", t
    names.structs[0xC00] = ("GameplayEventData", 168, 8)             # by value, as the RPCs take it
    t = P.parameter(rec("Struct", "Payload", 0, 0xC00), names, base)
    assert (t["decl"], t["line"]) == ("FGameplayEventData Payload",
                                      "P_GET_STRUCT(FGameplayEventData,Z_Param_Payload);"), t
    names.structs[0xD00] = ("PlayerReservation", 80, 8)             # 4.20's size: the reference's is 64
    assert P.parameter(rec("Struct", "Player", 0, 0xD00), names, base) is None
    names.structs[0xE00] = ("AssetData", 80, 8)
    t = P.parameter(arr("OutAssetData", 0x180, {"type": "Struct", "flags": 0, "func": base + 0xE00}), names, base)
    assert t["line"] == "P_GET_TARRAY_REF(FAssetData,Z_Param_Out_OutAssetData);", t
    names.structs[0xA00] = ("SlateBrush", 120, 8)                    # the reference's, without ResourceHandle
    t = P.parameter(rec("Struct", "Icon", 0x180, 0xA00), names, base)
    assert t["line"] == "P_GET_STRUCT_REF(FSlateBrush,Z_Param_Out_Icon);", t
    names.structs[0xA80] = ("SlateBrush", 136, 8)                    # 4.20's size
    assert P.parameter(rec("Struct", "Icon", 0x180, 0xA80), names, base) is None
    assert "EViewTargetBlendFunction" in P.MODELLED_ENUMS                # defined by the shims, not redeclared
    assert "EFortItemEntryState::Type" in P.MODELLED_ENUMS and P.MODELLED_STRUCTS["FortItemEntry"] == (192, 8)
    assert P.MODELLED_STRUCTS["PointerEvent"] == (104, 8)                # the reference's, without Force
    assert P.MODELLED_STRUCTS["Geometry"] == (56, 4)                     # out-of-line constructor
    assert P.MODELLED_STRUCTS["SlateBrush"] == (120, 8)                  # the reference's, without ResourceHandle
    assert "ESlateBrushDrawType::Type" in P.MODELLED_ENUMS and P.MODELLED_STRUCTS["SlateColor"] == (40, 8)
    t = P.parameter(rec("Text", "Label", 0), names, base)
    assert (t["decl"], t["line"]) == ("FText Label", "P_GET_PROPERTY(UTextProperty,Z_Param_Label);"), t
    t = P.parameter(rec("Text", "Label", const | out | ref), names, base)
    assert (t["decl"], t["line"]) == ("FText const& Label", "P_GET_PROPERTY_REF(UTextProperty,Z_Param_Out_Label);"), t
    wrapper = P.CPF_UOBJECTWRAPPER
    t = P.parameter(rec("Class", "Kind", wrapper, 0x100), names, base)               # TSubclassOf<AActor>
    assert (t["decl"], t["line"]) == ("TSubclassOf<AActor> Kind", "P_GET_OBJECT(UClass,Z_Param_Kind);"), t
    t = P.parameter(rec("Class", "Kind", wrapper | out, 0x100), names, base)         # bPassAsNoPtr
    assert t["line"] == "P_GET_OBJECT_REF_NO_PTR(TSubclassOf<AActor>,Z_Param_Out_Kind);", t
    t = P.parameter(rec("Class", "Kind", wrapper | out | P.CPF_RETURNPARM, 0x100), names, base)
    assert (t["ret"], t["store"]) == ("TSubclassOf<AActor>", "TSubclassOf<AActor>"), t
    assert P.parameter(rec("Interface", "Item", 0), names, base) is None            # not modelled
    assert P.enum_declarations(names) == ["enum class EMode : uint8 {};", "namespace ERes { enum Type {}; }"]
    print("uht parameters: ok")


def test_vtable_store() -> None:
    """InternalConstructor<C> -> (conditional tail jump) C::C -> super ctor, then [this] = vtable."""
    from types import SimpleNamespace as NS
    sys.path.insert(0, str(REPO_ROOT / "tools" / "analysis"))
    import capstone
    import vtables as V
    ic = bytes.fromhex("488b09" "4885c9" "0f85f40f0000" "c3")         # obj = X.GetObj(); if (obj) jmp 0x2000
    ctor = bytes.fromhex("4053" "4883ec20" "488bd9" "e8f20f0000"         # push rbx; ...; call Super::Super
                         "488d05eb2f0000" "488903"                       # lea rax, [0x5000]; mov [rbx], rax
                         "4883c420" "5b" "c3")
    img = FakeImage({0x1000: ic + b"\xcc" * 0x40, 0x2000: ctor + b"\xcc" * 0x40})
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    rdata = NS(contains_rva=lambda r: 0x5000 <= r < 0x6000)
    assert V.constructor_vtable(md, img, {}, rdata, 0x1000) == (0x5000, 0x2000, []), \
        V.constructor_vtable(md, img, {}, rdata, 0x1000)
    print("vtable store: ok")


STATICENUM_PROBE = """struct UEnum;
UEnum* FNGC_Make(int);
UEnum* EZeta_StaticEnum() { static UEnum* Singleton = nullptr; if (!Singleton) Singleton = FNGC_Make(3); return Singleton; }
UEnum* EAlpha_StaticEnum() { static UEnum* Singleton = nullptr; if (!Singleton) Singleton = FNGC_Make(1); return Singleton; }
UEnum* EMid_StaticEnum() { static UEnum* Singleton = nullptr; if (!Singleton) Singleton = FNGC_Make(2); return Singleton; }
static struct FNGCUnityPrologue { FNGCUnityPrologue(); } GNGCUnityPrologue;
struct FDefer { FDefer(UEnum* (*)()); };
static FDefer DZeta(EZeta_StaticEnum), DAlpha(EAlpha_StaticEnum), DMid(EMid_StaticEnum);
"""


def test_staticenum_layout() -> None:
    """Every unity unit defines its external StaticEnum functions before the prologue, in the
    order of its FCompiledInDeferEnum fragments (source order). With MSVC v140 present, also
    check the compiler property this relies on: external functions' static locals are laid out
    in definition order, ahead of the plain .bss."""
    import re
    unity = REPO_ROOT / "FortniteGameCode" / "Source" / "Generated" / "UHT" / "Unity"
    inc = re.compile(r'#include "\.\./Enums/[^/]+/(\w+)\.(staticenum|defer)\.gen\.cpp"')
    units = 0
    for f in sorted(unity.glob("*.gen.cpp")):
        src = f.read_text(encoding="utf-8")
        prologue = src.find('#include "FortniteGameCode/UnityPrologue.h"')
        found = list(inc.finditer(src))
        se = [m for m in found if m.group(2) == "staticenum"]
        assert all(0 <= m.start() < prologue for m in se), f.name
        assert [m.group(1) for m in se] == [m.group(1) for m in found if m.group(2) == "defer"], f.name
        units += bool(se)
    assert units, "no unit defines a StaticEnum"
    for f in (unity.parent / "Enums").rglob("*.staticenum.gen.cpp"):
        assert not re.search(r"static UEnum\* \w+_StaticEnum\(", f.read_text(encoding="utf-8")), f.name
    # A unit's GlobalVectorConstants must follow its StaticEnum functions: no shim header may
    # define them or include TransformRecovered.h (the fragments include the shims); each unit
    # defines its own after the StaticEnum includes and includes FTransform only after both
    # constants its default constructor reads.
    shims = REPO_ROOT / "FortniteGameCode" / "Shims" / "FortniteGameCode"
    transform = '#include "FortniteGameCode/TransformRecovered.h"'
    for h in sorted(shims.glob("*.h")):
        text = h.read_text(encoding="utf-8")
        assert transform not in text and "static const VectorRegister" not in text, h.name
    with_constants = 0
    for f in sorted(unity.glob("*.gen.cpp")):
        src = f.read_text(encoding="utf-8")
        block = src.find("namespace GlobalVectorConstants")
        if block < 0:
            assert transform not in src, f.name
            continue
        with_constants += 1
        prologue = src.find('#include "FortniteGameCode/UnityPrologue.h"')
        assert all(m.start() < block for m in inc.finditer(src) if m.group(2) == "staticenum"), f.name
        assert block < prologue, f.name
        if transform in src:
            t = src.find(transform)
            assert src.find(" FloatOne = ") < t and src.find(" XYZMask = ") < t and -1 not in (
                src.find(" FloatOne = "), src.find(" XYZMask = ")), f.name
    assert with_constants, "no unit defines its vector constants"
    import msvc
    if not msvc.VS140_VCVARS.exists():
        print(f"staticenum layout: ok ({units} units; MSVC v140 not present, compile probe skipped)")
        return
    import tempfile
    from coff import CoffObject
    with tempfile.TemporaryDirectory() as tmp:
        src, obj = Path(tmp) / "probe.cpp", Path(tmp) / "probe.obj"
        src.write_text(STATICENUM_PROBE, encoding="utf-8")
        r = msvc.compile_cpp(src, obj)
        assert obj.exists(), r.stdout[-800:]
        bss = [s for s, _, _ in CoffObject(obj).data_layout().get(".bss", [])]
    got = [re.match(r"\?Singleton@\?1\?\?(\w+)_StaticEnum@@", s).group(1) if s.startswith("?Singleton@") else s
           for s in bss]
    assert got[:4] == ["EZeta", "EAlpha", "EMid", "?GNGCUnityPrologue@@3UFNGCUnityPrologue@@A"], got
    print(f"staticenum layout: ok ({units} units; definition-order probe)")


def test_interface_classes() -> None:
    """Every native interface in Classes.gen.h has UHT's GENERATED_IINTERFACE_BODY typedefs and
    its two leading slots, and only interfaces' exec thunks are defined as I<Name> members."""
    import re
    header = REPO_ROOT / "FortniteGameCode" / "Source" / "Generated" / "UHT" / "Classes.gen.h"
    text = header.read_text(encoding="utf-8")
    found = re.findall(r"^class (I\w+)\n\{\npublic:\n\ttypedef (U\w+) UClassType;\n\ttypedef (I\w+) ThisClass;\n(.*?)\n\};",
                       text, re.M | re.S)
    assert found, "no native interface declared"
    for iname, uname, this, body in found:
        assert iname == this == "I" + uname[1:], iname
        if "virtual" in body:
            assert body.startswith(f"\tvirtual ~{iname}();  // slot 0") and "_getUObject() const;  // slot 1" in body, iname
    print(f"interface classes: ok ({len(found)})")


def test_vector_constants() -> None:
    """Naming a unit's .CRT$XCU constant values in header definition order."""
    sys.path.insert(0, str(REPO_ROOT / "tools" / "analysis"))
    import struct
    import unity_order as U
    one, xyz = struct.pack("<4f", 1, 1, 1, 1), struct.pack("<4I", 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    sign_mask = struct.pack("<4I", *[0x7FFFFFFF] * 4)
    assert U.name_vector_constants([one, xyz, sign_mask]) == ["FloatOne", "XYZMask", "SignMask"]
    # {1,1,1,1} after XYZMask can only be RotationSignificantThreshold (defined last).
    assert U.name_vector_constants([xyz, one]) == ["XYZMask", "RotationSignificantThreshold"]
    assert U.name_vector_constants([xyz, xyz]) is None              # one definition per name
    assert U.name_vector_constants([b"\x01" * 16]) is None           # not a header constant
    print("vector constants: ok")


def test_local_prediction() -> None:
    from compare import local_prediction
    # Layout [a=0][b=8][s=16][c=24][d=32]; a layout gap in the reference between b and s.
    n = [(0, 0x1010, "a"), (8, 0x1010, "b"), (24, 0x2010, "c"), (32, 0x2010, "d")]
    assert local_prediction(16, n) is None                                # sides disagree
    assert local_prediction(16, n[2:]) == (0x2010, ["c", "d"])            # one side only
    agree = [(0, 0x3010, "a"), (24, 0x3010, "c"), (40, 0x9999, "far")]
    assert local_prediction(16, agree) == (0x3010, ["a", "c"])            # far block cannot outvote
    assert local_prediction(16, []) is None
    print("local section-relative: ok")


def test_section_relative_runs() -> None:
    """Gap next to the symbol: the strictly longer run of agreeing neighbours decides."""
    from types import SimpleNamespace as NS
    from compare import Resolver
    names = [f"s{i}" for i in range(7)]
    syms = {n: NS(name=n, section=1, value=8 * i, storage=3) for i, n in enumerate(names)}
    obj = NS(symbols=list(syms.values()), sections=[NS(name=".bss", data=b"", chars=0xC0000080, relocs=[])],
             symbol=lambda n: syms.get(n), data_layout=lambda: {".bss": [(n, 8 * i, 3) for i, n in enumerate(names)]})
    r = Resolver.__new__(Resolver)
    r.functions, r.known, r.data_cache, r.data_notes, r._literal_copies, r._groups = {}, {}, {}, {}, {}, {}
    r._unobserved, r._literal_copy_sets, r.entry_addrs = {}, {}, {}
    r.hay_rva, r.hay, r.by_addr = 0, b"", {}
    r.entry_names = {10 + i: f"F{i}" for i in range(7)}
    # Symbol s<i> is observed only by entry 10+i: s0..s2 in block A (base 0x1000), s4..s5 in
    # block B (base 0x2000), s6 unobserved.
    r.observations = {("o", f"s{i}"): {0x1000 + 8 * i: {10 + i}} for i in range(3)}
    r.observations.update({("o", f"s{i}"): {0x2000 + 8 * i: {10 + i}} for i in (4, 5)})
    got = r.resolve(obj, "o", "s3", exclude=13)
    assert [g[0] for g in got] == [0x1018] and "longer run" in got[0][1], got    # 3 vs 2 neighbours
    r.observations[("o", "s6")] = {0x2030: {16}}                                   # now 3 vs 3
    assert r.resolve(obj, "o", "s3", exclude=13) == []
    got = r.resolve(obj, "o", "s1", exclude=11)                                    # both sides in block A
    assert [g[0] for g in got] == [0x1008] and "(local)" in got[0][1], got
    # A .bss slot another entry observes holding another symbol is not this one's: that side
    # walked past a static the layout lacks, so the other side decides.
    del r.observations[("o", "s6")]
    r.by_addr = {0x1018: {("p", "x"): {99}}}
    got = r.resolve(obj, "o", "s3", exclude=13)
    assert [g[0] for g in got] == [0x2018] and "holds another symbol" in got[0][1], got
    r.by_addr[0x2018] = {("p", "y"): {98}}                                       # both taken: nothing
    assert r.resolve(obj, "o", "s3", exclude=13) == []
    r.by_addr = {0x1008: {("p", "x"): {99}}}                                     # the agreed slot is taken
    assert r.resolve(obj, "o", "s1", exclude=11) == []
    r.by_addr = {0x1008: {("o", "s1"): {11}}}                                    # its own observation is no claim
    assert [g[0] for g in r.resolve(obj, "o", "s1", exclude=11)] == [0x1008]
    print("section-relative runs: ok")


def test_section_relative_tiebreaks() -> None:
    """Disagreeing sides with equal runs: a side that puts another static of the symbol's own
    function on a held slot loses; so does a side whose nearest neighbour is a copy several
    objects define, kept from another object."""
    from types import SimpleNamespace as NS
    import compare
    from compare import Resolver, static_scope
    T, M = "?X@?1??F@@YAXXZ@4HA", "?$TSS0@?1??F@@YAXXZ@4HA"
    assert static_scope(T) == static_scope(M) == "?1??F@@YAXXZ"
    assert static_scope("??_7FFoo@@6B@") is None and static_scope("$SG12") is None

    def setup(secname, chars, names, storage):
        syms = {n: NS(name=n, section=1, value=8 * i, storage=storage) for i, n in enumerate(names)}
        obj = NS(symbols=list(syms.values()), sections=[NS(name=secname, data=bytes(8 * len(names)), chars=chars, relocs=[])],
                 symbol=lambda n: syms.get(n),
                 data_layout=lambda: {secname: [(n, 8 * i, storage) for i, n in enumerate(names)]})
        r = Resolver.__new__(Resolver)
        r.functions, r.known, r.data_cache, r.data_notes, r._literal_copies, r._groups = {}, {}, {}, {}, {}, {}
        r._unobserved, r._literal_copy_sets, r.entry_addrs = {}, {}, {}
        r.hay_rva, r.hay, r.by_addr, r._pointers = 0, b"", {}, None
        r.entry_names = {i: f"F{i}" for i in range(20)}
        return r, obj
    # .bss [a0 a1 T M b0 b1]: a0, a1 predict 0x1010, b0, b1 0x2010; equal runs, the left is nearer.
    names = ["a0", "a1", T, M, "b0", "b1"]
    r, obj = setup(".bss", 0xC0000080, names, 3)
    r.observations = {("o", "a0"): {0x1000: {10}}, ("o", "a1"): {0x1008: {11}},
                      ("o", "b0"): {0x2020: {14}}, ("o", "b1"): {0x2028: {15}}}
    got = r.resolve(obj, "o", T, exclude=12)
    assert [g[0] for g in got] == [0x1010] and "nearer side" in got[0][1], got
    r.by_addr = {0x1018: {("p", "q"): {99}}}               # the left's shift puts M on another's slot
    got = r.resolve(obj, "o", T, exclude=12)
    assert [g[0] for g in got] == [0x2010] and "same function" in got[0][1], got
    r.by_addr = {0x1018: {("o", M): {99}}}                 # M itself there: no claim
    assert [g[0] for g in r.resolve(obj, "o", T, exclude=12)] == [0x1010]
    # .bss [z a0 a1 T g b0 b1]: a0 and a1 (the left's) are defined by other objects too; the
    # left has the nearer neighbour, and runs are equal.
    names = ["z", "a0", "a1", "T", "g", "b0", "b1"]
    obs = {"a0": {0x1000: {10}}, "a1": {0x1008: {11}}, "b0": {0x2028: {14}}, "b1": {0x2030: {15}}}
    r, obj = setup(".rdata", 0x40000040, names, 2)                            # read-only: not applied
    r.observations, r._defs, r.shared_data = dict(obs), {}, {"a0": ["p.obj", "o"], "a1": ["p.obj", "o"]}
    assert [g[0] for g in r.resolve(obj, "o", "T", exclude=12)] == [0x1010]
    r, obj = setup(".bss", 0xC0000080, names, 2)
    r.observations, r._defs = dict(obs), {}
    assert [g[0] for g in r.resolve(obj, "o", "T", exclude=12)] == [0x1010]   # nearer side
    r.shared_data = {"a0": ["p.obj", "o"], "a1": ["p.obj", "o"]}
    got = r.resolve(obj, "o", "T", exclude=12)                                # a1 outside the own span
    assert [g[0] for g in got] == [0x2018] and "kept from another" in got[0][1], got
    r.observations["z"], r._spans = {0x0FF8: {9}}, None                       # z (own) puts a1 inside
    assert [g[0] for g in r.resolve(obj, "o", "T", exclude=12)] == [0x1010]
    del r.observations["z"]
    r._spans, r.shared_data["T"] = None, ["p.obj", "o"]                       # T itself is shared
    assert [g[0] for g in r.resolve(obj, "o", "T", exclude=12)] == [0x1010]
    print("section-relative tie-breaks: ok")


def test_match_queue() -> None:
    import match_queue as Q
    assert Q.kind("$SG175471") == "string literal ($SG, per-occurrence copy)"
    assert Q.kind("?StaticClass@AFoo@@SAPEAVUClass@@XZ") == "<Class>::StaticClass"
    assert Q.kind("?EFoo_StaticEnum@@YAPEAVUEnum@@XZ") == "<Enum>_StaticEnum"
    assert Q.kind("?Singleton@?1??EFoo_StaticEnum@@YAPEAVUEnum@@XZ@4PEAV2@EA") == "singleton (.bss)"
    assert Q.kind("??4FSlateBrush@@QEAAAEAU0@AEBU0@@Z") == "constructor / assignment"
    e = {"start_rva": "0x10", "name": "f", "category": "c", "in_denominator": True, "match": "partial",
         "byte_diff": {"differing_bytes": 3, "unresolved_relocations": [{"offset": "0x1", "symbol": "$SG1"}]}}
    assert Q.causes(e) == ["string literal ($SG, per-occurrence copy)", "differing bytes"]
    x = dict(e, start_rva="0x20", match="exact")
    doc, groups = Q.build([e, x, dict(e, start_rva="0x30", in_denominator=False)])
    assert doc["total"] == 1 and doc["groups"][0]["examples"] == ["0x10 f"], doc  # exact and outside skipped
    print("match queue: ok")


def test_accessor_mangling() -> None:
    sys.path.insert(0, str(REPO_ROOT / "tools" / "codegen"))
    from uht_accessors import mangle
    assert mangle("UCommonTextStyle", "GetLineHeightPercentage", "float", [], True, {}) == \
        "?GetLineHeightPercentage@UCommonTextStyle@@QEBAMXZ"
    assert mangle("UCommonUserWidget", "SetConsumePointerInput", None, ["bool"], False, {}) == \
        "?SetConsumePointerInput@UCommonUserWidget@@QEAAX_N@Z"
    assert mangle("UCommonTabListWidget", "GetLinkedSwitcher", "UCommonWidgetSwitcher*", [], True, {}) == \
        "?GetLinkedSwitcher@UCommonTabListWidget@@QEBAPEAVUCommonWidgetSwitcher@@XZ"
    assert mangle("UFoo", "GetOuterFoo", "UFoo*", [], True, {}) == "?GetOuterFoo@UFoo@@QEBAPEAV1@XZ"   # back-reference
    assert mangle("UFoo", "GetState", "EFoo", [], True, {"EFoo": 1}) == "?GetState@UFoo@@QEBA?AW4EFoo@@XZ"
    assert mangle("UFoo", "SetMode", None, ["EMode::Type"], False, {"EMode::Type": 1}) == \
        "?SetMode@UFoo@@QEAAXW4Type@EMode@@@Z"
    assert mangle("UFoo", "GetPoint", "FVector", [], True, {}) == "?GetPoint@UFoo@@QEBA?AUFVector@@XZ"
    assert mangle("UFoo", "SetPoint", None, ["const FVector&"], False, {}) == "?SetPoint@UFoo@@QEAAXAEBUFVector@@@Z"
    assert mangle("UFoo", "GetPad", None, ["FMargin&"], True, {}) == "?GetPad@UFoo@@QEBAXAEAUFMargin@@@Z"
    # Template-ids: class templates (V), arguments with a fresh back-reference table (v140 probes).
    assert mangle("UCommonListView", "GetSelectionModeBP", "TEnumAsByte<ESelectionMode::Type>", [], True,
                  {"ESelectionMode::Type": 1}) == \
        "?GetSelectionModeBP@UCommonListView@@QEBA?AV?$TEnumAsByte@W4Type@ESelectionMode@@@@XZ"
    assert mangle("UFoo", "GetSelf", "TSubclassOf<UFoo>", [], True, {}) == "?GetSelf@UFoo@@QEBA?AV?$TSubclassOf@VUFoo@@@@XZ"
    assert mangle("UFoo", "SetEffect", None, ["TSubclassOf<UGameplayEffect>"], False, {}) == \
        "?SetEffect@UFoo@@QEAAXV?$TSubclassOf@VUGameplayEffect@@@@@Z"
    print("accessor mangling: ok")


def test_accessor_shapes() -> None:
    sys.path.insert(0, str(REPO_ROOT / "tools" / "codegen"))
    from types import SimpleNamespace as I
    from uht_accessors import bit_shape, copy_shape
    ins = lambda *t: [I(mnemonic=x.split(" ", 1)[0], op_str=x.split(" ", 1)[1] if " " in x else "") for x in t]  # noqa: E731
    # FVector by value: 12 bytes from [rcx+0x3f0] to the return slot, which is returned.
    s = copy_shape(ins("mov eax, dword ptr [rcx + 0x3f8]", "movsd xmm0, qword ptr [rcx + 0x3f0]",
                       "movsd qword ptr [rdx], xmm0", "mov dword ptr [rdx + 8], eax", "mov rax, rdx"))
    assert s == {"dst": "rdx", "src": "rcx", "delta": 0x3F0, "size": 12, "ret_rdx": True}, s
    s = copy_shape(ins("movups xmm0, xmmword ptr [rcx + 0x2a0]", "movups xmmword ptr [rdx], xmm0"))
    assert s["size"] == 16 and not s["ret_rdx"]                               # an out parameter
    assert copy_shape(ins("movsd xmm0, qword ptr [rcx + 0x10]", "movsd qword ptr [rdx + 4], xmm0")) is None  # gap at 0
    assert bit_shape(ins("mov eax, dword ptr [rcx + 0x69c]", "shr eax, 2", "and eax, 1")) == \
        {"kind": "get", "offset": 0x69C, "width": 4, "bit": 2, "ternary": False}
    assert bit_shape(ins("mov eax, dword ptr [rcx + 0xa84]", "shr eax, 4", "and al, 1"))["ternary"]  # b ? true : false
    assert bit_shape(ins("and dword ptr [rcx + 0x69c], 0xfffffffe", "movzx eax, dl", "and eax, 1",
                         "or dword ptr [rcx + 0x69c], eax")) == {"kind": "set", "offset": 0x69C, "width": 4, "bit": 0}
    assert bit_shape(ins("and dword ptr [rcx + 0x69c], 0xfffffffd", "movzx eax, dl", "and eax, 1",
                         "or dword ptr [rcx + 0x69c], eax")) is None          # clears bit 1, sets bit 0
    from uht_accessors import cmp_shape, guard_shape
    assert cmp_shape(ins("cmp dword ptr [rcx + 0x2f0], 0xffffffff", "setne al")) == \
        {"offset": 0x2F0, "width": 4, "imm": 0xFFFFFFFF, "cc": "ne"}
    assert cmp_shape(ins("cmp qword ptr [rcx + 0x8], 0", "sete cl")) is None              # not the return register
    # Ptr ? Ptr->X : 0 with the null path straight after the ret: a bare ret (rax is zero) or a
    # zeroing instruction.
    import capstone

    class Img:
        def __init__(self, code: dict):
            self.code = code

        def read(self, rva, n):
            return self.code[rva][:n]
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    body = [I(mnemonic="mov", op_str="rax, qword ptr [rcx + 0x208]"), I(mnemonic="test", op_str="rax, rax"),
            I(mnemonic="je", op_str="0x1014"), I(mnemonic="movzx", op_str="eax, byte ptr [rax + 0x180]")]
    ret = I(mnemonic="ret", op_str="", address=0x1013)
    g = guard_shape(body, ret, Img({0x1014: b"\xc3" + b"\xcc" * 15}), md)
    assert g == {"ptr": 0x208, "offset": 0x180, "wc": "b1", "zero": "rax", "end": 0x1015}, g
    g = guard_shape(body, ret, Img({0x1014: b"\x0f\x57\xc0\xc3" + b"\xcc" * 12}), md)      # xorps xmm0, xmm0; ret
    assert g["zero"] == "xorps xmm0, xmm0" and g["end"] == 0x1018, g
    assert guard_shape(body, I(mnemonic="ret", op_str="", address=0x1000), Img({0x1001: b"\xc3" * 16}), md) is None
    print("accessor shapes: ok")


def test_split_objects() -> None:
    sys.path.insert(0, str(REPO_ROOT / "tools" / "analysis"))
    from unity_order import split_objects

    def cls(name, obj, lit, ti):
        return {"kind": "class", "name": name, "auto_object": f"0x{obj:08X}", "name_literal": f"0x{lit:08X}",
                "table_index": ti}

    def enum(name, lit, ti):
        return {"kind": "enum", "name": name, "name_literal": f"0x{lit:08X}", "table_index": ti}

    # Two runs (0x1000.., 0x2000..) whose literal ranges are disjoint: two objects. The enum
    # between them goes with the object whose literal range holds its literal.
    items = [cls("A", 0x1000, 0x500, 0), cls("B", 0x1028, 0x510, 1), enum("E", 0x900, 2),
             cls("C", 0x2000, 0x900, 3), cls("D", 0x2028, 0x910, 4)]
    out, st = split_objects([{"index": 0, "marker_unit": 0, "package": "/Script/X", "items": items}])
    assert [[i["name"] for i in u["items"]] for u in out] == [["A", "B"], ["E", "C", "D"]], out
    assert st["units cut into objects"] == 1 and [u["index"] for u in out] == [0, 1]
    # Interleaved literals: one object emitted in two batches, kept whole.
    items2 = [cls("A", 0x1000, 0x500, 0), cls("B", 0x1028, 0x920, 1), cls("C", 0x2000, 0x700, 2)]
    out, st = split_objects([{"index": 0, "marker_unit": 0, "package": "/Script/X", "items": items2}])
    assert len(out) == 1 and st["units kept whole: runs of one object (literals interleave)"] == 1
    # An item between the objects whose literal lies in neither range: not cut.
    items3 = [cls("A", 0x1000, 0x500, 0), enum("E", 0x700, 1), cls("C", 0x2000, 0x900, 2)]
    out, st = split_objects([{"index": 0, "marker_unit": 0, "package": "/Script/X", "items": items3}])
    assert len(out) == 1 and st["units kept whole: an item between objects is not placed"] == 1
    print("split objects: ok")


def test_folded_and_code_run() -> None:
    """ICF-folded bodies and InternalConstructor runs resolve only from other entries' observations."""
    from types import SimpleNamespace as NS
    from compare import Resolver
    CODE = 0x60501020            # code | COMDAT | align 16
    r = Resolver.__new__(Resolver)
    r.observations, r.entry_names, r.folded_obs, r._code_groups, r.by_addr = {}, {}, {}, {}, {}

    def obj_of(secs, names):
        fi = {n: (0, len(sc.data), sc) for n, sc in zip(names, secs)}
        return NS(sections=secs, function_index=lambda: fi,
                  functions=lambda: [(NS(name=n), sc) for n, sc in zip(names, secs)])
    leaf = NS(index=1, name=".text$mn", chars=CODE, data=bytes.fromhex("33c0c3"), relocs=[])
    reloc = NS(index=2, name=".text$mn", chars=CODE, data=bytes.fromhex("e900000000"), relocs=[NS(offset=1)])
    o = obj_of([leaf, reloc], ["F", "J"])
    fb = Resolver._folded_body(o, "F")
    assert fb == (".text$mn", bytes.fromhex("33c0c3")) and Resolver._folded_body(o, "J") is None
    r.folded_obs = {fb: {0x5000: {1, 2}}}
    assert r._observed_folded(fb, 3)[0] == {0x5000}
    r.folded_obs = {fb: {0x5000: {3}}}
    assert r._observed_folded(fb, 3)[0] == set()                  # the entry's own observation
    r.folded_obs = {fb: {0x5000: {1}, 0x6000: {2}}}
    assert r._observed_folded(fb, 3)[0] == {0x5000, 0x6000}       # conflicting: resolve() declines

    # A unit's GetPrivateStaticClass sections give the run order A, B, C, D. A, B and D have
    # compiled 20-byte instances (32-byte slots); C's instance is declared only.
    ic = lambda c: f"??$InternalConstructor@V{c}@@@@YAXAEBVFObjectInitializer@@@Z"
    gp = lambda c: f"?GetPrivateStaticClass@{c}@@CAPEAVUClass@@XZ"
    body = bytes.fromhex("488b014885c0740b488bd1488bc8e900000000c3")
    secs, names = [], []
    for k, c in enumerate("ABCD"):
        secs.append(NS(index=k + 1, name=".text$mn", chars=CODE, data=bytes(8), relocs=[NS(offset=1, symbol=ic(c))]))
        names.append(gp(c))
    for k, c in enumerate("ABD"):
        secs.append(NS(index=k + 5, name=".text$mn", chars=CODE, data=body, relocs=[NS(offset=15, symbol="?ctor")]))
        names.append(ic(c))
    o = obj_of(secs, names)
    r._rf_end, r.img = {0x1040: 0x1069}, None      # C's inlined form: 41 bytes, a 48-byte slot

    def run(sym, obs, extra=None):
        r.observations = {ic(c): {a: {n}} for n, (c, a) in enumerate(obs.items(), 1)}
        r.by_addr = {}
        for c, a in obs.items():
            r.by_addr.setdefault(a, {})[ic(c)] = {list(obs).index(c) + 1}
        for a, k in (extra or {}).items():
            r.by_addr.setdefault(a, {}).update(k)
        got = r._internal_constructor_run(o, "u", ic(sym), 9)
        return got[0][0] if got else None
    assert run("B", {"A": 0x1000, "C": 0x1040, "D": 0x1070}) == 0x1020        # both sides agree
    assert run("B", {"A": 0x1000, "C": 0x1050, "D": 0x1080}) is None          # a gap: they disagree
    assert run("D", {"A": 0x1000, "B": 0x1020, "C": 0x1040}) is None          # one side, no image
    assert run("C", {"A": 0x1000, "B": 0x1020, "D": 0x1070}) == 0x1040        # declared only: its extent
    # B folded with E elsewhere: B's slot is empty, so C follows A directly.
    assert run("C", {"A": 0x1000, "B": 0x9000, "D": 0x1050}, {0x9000: {ic("E"): {7}}}) is None
    r._rf_end = {0x1020: 0x1049}
    assert run("C", {"A": 0x1000, "B": 0x9000, "D": 0x1050}, {0x9000: {ic("E"): {7}}}) == 0x1020
    # One side only: the reference must hold B's body at the prediction, with nothing else seen there.
    r.dimg = NS(read=lambda a, n: (body if a == 0x1020 else bytes(n))[:n])
    assert run("B", {"A": 0x1000}) == 0x1020
    assert run("B", {"A": 0x1000}, {0x1020: {"?Other": {5}}}) is None
    r.dimg = NS(read=lambda a, n: bytes(n))
    assert run("B", {"A": 0x1000}) is None
    assert r._internal_constructor_run(o, "u", gp("A"), 9) is None
    # The sides disagree, and the right side's prediction is another unit's instance, observed
    # (the runs interleave): only the left side is left, checked against the reference body.
    r.dimg = NS(read=lambda a, n: (body if a == 0x1020 else bytes(n))[:n])
    r._rf_end = {}
    assert run("B", {"A": 0x1000, "C": 0x1060}, {0x1040: {ic("Foreign"): {5}}}) == 0x1020
    assert run("B", {"A": 0x1000, "C": 0x1060}) is None                        # neither side held
    # Declared only (C), one side: the reference must start an InternalConstructor with an
    # inlined constructor there: [rcx] (X.GetObj()) loaded and tested for null, or a jump to one.
    shape = bytes.fromhex("40534883ec20488b194885db7453488b")
    code = {0x1040: shape, 0x2000: shape, 0x3000: bytes.fromhex("e9fbefffffcc") + bytes(10),
            0x4000: bytes.fromhex("40534883ec20488b1a4885db7453488b")}
    r.dimg = NS(read=lambda a, n: code.get(a, bytes(16))[:n])
    r._rf_end = {0x1040: 0x1069, 0x2000: 0x2029, 0x4000: 0x4029}
    assert run("C", {"A": 0x1000, "B": 0x1020}) == 0x1040
    r._rf_end = {0x2000: 0x2029}
    assert run("C", {"A": 0x1000, "B": 0x1020}) is None                        # no function starts there
    assert r._inlined_constructor_shape(0x3000)                                # jmp to such a function
    r._rf_end = {0x4000: 0x4029}
    assert not r._inlined_constructor_shape(0x4000)                            # [rdx], not X.GetObj()
    print("folded bodies and code runs: ok")


def test_pooled_constants() -> None:
    """__real@ constants: the only aligned copy, or the only copy scalar code elsewhere loads."""
    import struct as _s
    from types import SimpleNamespace as NS
    from compare import Resolver
    r = Resolver.__new__(Resolver)
    one = _s.pack("<f", 1.0)
    r.hay_rva, r.hay = 0x1000, bytes(4) + one + bytes(4) + one + bytes(4)       # copies at 0x1004, 0x100C
    r.entry_ranges = {7: (0x200, 0x240)}
    r._scalar_ref_index = {4: {0x100C: [0x300]}}                                 # movss loads 0x100C
    assert [p for p, _ in r._pooled_constant("__real@3f800000", 7)] == [0x100C]
    r._scalar_ref_index = {4: {0x100C: [0x210]}}                                 # only the entry under test
    assert r._pooled_constant("__real@3f800000", 7) == []
    r._scalar_ref_index = {4: {0x100C: [0x300], 0x1004: [0x400]}}               # two loaded copies
    r._rf_begins, r._rf_pairs = [], []
    assert r._pooled_constant("__real@3f800000", 7) == []
    # Two loaded copies, one loaded by far more functions: the pooled one (10 and 10x).
    sites = [0x1000 + 0x10 * k for k in range(20)]
    r._rf_pairs = [(s, s + 8) for s in sites] + [(0x5000, 0x5008)]
    r._rf_begins = [b for b, _ in r._rf_pairs]
    r._scalar_ref_index = {4: {0x100C: sites, 0x1004: [0x5000]}}
    assert [p for p, _ in r._pooled_constant("__real@3f800000", 7)] == [0x100C]
    r._scalar_ref_index = {4: {0x100C: sites[:9], 0x1004: [0x5000]}}            # under 10 functions
    assert r._pooled_constant("__real@3f800000", 7) == []
    r._scalar_ref_index = {4: {0x100C: sites, 0x1004: [0x5000, 0x1000, 0x1010]}}  # 20 against 3: under 10x
    assert r._pooled_constant("__real@3f800000", 7) == []
    r.__dict__.pop("_constant_copies", None)
    r.hay = bytes(4) + _s.pack("<f", 0.25) + bytes(8)                            # unique value
    assert [p for p, _ in r._pooled_constant("__real@3e800000", 7)] == [0x1004]
    assert r._pooled_constant("?Other@@3MA", 7) == []
    # The scan itself: F3 0F 59 05 <disp32> is mulss xmm0, [rip+disp].
    code = bytes.fromhex("90") + bytes.fromhex("f30f5905") + (0x1000 - 0x500 - 9).to_bytes(4, "little", signed=True)
    code += bytes.fromhex("0f5905") + (0x1000 - 0x500 - 17).to_bytes(4, "little", signed=True)   # mulps: packed
    r2 = Resolver.__new__(Resolver)
    r2.img = NS(sections=[NS(rva=0x500, vsize=len(code))])
    r2.dimg = NS(read=lambda a, n: code[:n])
    refs = r2._scalar_refs(4)
    assert refs == {0x1000: [0x504]}, refs
    assert r2._packed_refs() == {0xFFF: [0x50B]}                                 # mulps only (its disp reaches 0xFFF)
    # __xmm@ constants: the value is the name, highest lane first; packed loads decide.
    v = _s.pack("<4f", 0.0, 1.0, 0.0, 0.0)                                         # __xmm@...3f800000 00000000
    r.__dict__.pop("_constant_copies", None)
    r.hay = bytes(16) + v + bytes(16) + v                                         # aligned copies at 0x1010, 0x1030
    r._scalar_ref_index = {16: {0x1030: [0x300]}}
    name = "__xmm@" + "00000000" + "00000000" + "3f800000" + "00000000"
    assert [p for p, _ in r._pooled_constant(name, 7)] == [0x1030]
    r._scalar_ref_index = {16: {0x1030: [0x300], 0x1010: [0x400]}}
    assert r._pooled_constant(name, 7) == []
    print("pooled constants: ok")


def test_secrel_fields() -> None:
    """SECREL fields (thread_local variables such as _Init_thread_epoch) are offsets into .tls."""
    import compare
    saved = compare.TLS_RVA
    try:
        compare.TLS_RVA = None
        assert compare._field_value("SECREL", 0x4BFE018, 0, 0, 0, 0) is None    # no .tls: unresolved
        compare.TLS_RVA = 0x4BFE000
        assert compare._field_value("SECREL", 0x4BFE018, 0, 0x1000, 0x13, 0x140000000) == 0x18
        assert compare._field_value("SECREL", 0x4BFE018, 4, 0x1000, 0x13, 0x140000000) == 0x1C
    finally:
        compare.TLS_RVA = saved
    print("secrel fields: ok")


def test_own_labels() -> None:
    """A jump table's $LN labels resolve inside their own function only; __ImageBase is RVA 0."""
    import compare
    from coff import CoffSection, CoffSymbol

    class Obj:
        def __init__(self):
            sec = CoffSection.__new__(CoffSection)
            sec.index = 3
            self.symbols = [CoffSymbol("f", 0x10, 3, 0x20, 2), CoffSymbol("$LN4", 0x30, 3, 0, 6),
                            None, CoffSymbol("$LN9", 0x80, 3, 0, 6), CoffSymbol("$LN4", 0x08, 4, 0, 6)]
            self._idx = {"f": (0x10, 0x60, sec)}

        def function_index(self):
            return self._idx

    o = Obj()
    assert compare.own_label(o, "f", "$LN4") == 0x20         # in f's section and range
    assert compare.own_label(o, "f", "$LN9") is None         # past f's end
    assert compare.own_label(o, None, "$LN4") is None
    assert compare.own_label(o, "f", "__ImageBase") is None
    r = compare.Resolver.__new__(compare.Resolver)
    r.functions, r.known = {}, {}
    assert r.resolve(None, "", "__ImageBase")[0][0] == 0
    print("own labels: ok")


def test_package_bracket() -> None:
    """ReturnPackage: the one free slot between the statics of the classes whose FClassParams
    records bracket the package's FPackageParams record in .rdata."""
    from compare import Resolver
    r = Resolver.__new__(Resolver)
    rp = "?ReturnPackage@?1??Z_Construct_UPackage__Script_P@@YAPEAVUPackage@@XZ@4PEAV2@EA"
    psc = "?PrivateStaticClass@?1??GetPrivateStaticClass@UA@@CAPEAVUClass@@XZ@4PEAV3@EA"
    outer = "?OuterClass@?1??Z_Construct_UClass_UB@@YAPEAVUClass@@XZ@4PEAV2@EA"
    r._rdata_records = [(0x100, "class", "UA"), (0x200, "package", "Z_Construct_UPackage__Script_P"),
                        (0x300, "class", "UB")]

    def setup(obs):
        r.observations = {k: {v: {e}} for k, (v, e) in obs.items()}
        r.by_addr = {}
        for k, (v, e) in obs.items():
            r.by_addr.setdefault(v, {})[k] = {e}
        r._name_index = None
    setup({psc: (0x1000, 1), outer: (0x1018, 2), "?ReturnFunction@?1??Z_Construct_UFunction_UB_F@@YAPEAVUFunction@@XZ@4PEAV2@EA": (0x1010, 3)})
    assert [p for p, _ in r._package_bracket(rp, 9)] == [0x1008]
    setup({psc: (0x1000, 1), outer: (0x1018, 2)})                    # two free slots: nothing
    assert r._package_bracket(rp, 9) == []
    setup({psc: (0x1000, 1), outer: (0x1010, 2), rp: (0x1008, 9)})   # its own observation is no claim
    assert [p for p, _ in r._package_bracket(rp, 9)] == [0x1008]
    assert r._package_bracket(psc, 9) == []                           # not a package's static
    print("package bracket: ok")


def test_record_bracket() -> None:
    """A creator's static is the one free slot between its record-neighbours' statics."""
    from compare import Resolver
    r = Resolver.__new__(Resolver)
    rf = lambda c: f"?ReturnFunction@?1??{c}@@YAPEAVUFunction@@XZ@4PEAV2@EA"
    A, X, B = "Z_Construct_UFunction_C_A", "Z_Construct_UDelegateFunction_P_X__DelegateSignature", "Z_Construct_UFunction_C_B"
    r._record_runs = {rf(X): (rf(A), rf(B)), rf(A): (None, rf(X)), rf(B): (rf(X), None)}
    r._name_index = None

    def setup(obs):
        r.observations = {("o", k): {v: {e}} for k, (v, e) in obs.items()}
        r.by_addr = {}
        for k, (v, e) in obs.items():
            r.by_addr.setdefault(v, {})[("o", k)] = {e}
        r._name_index = None
    setup({rf(A): (0x100, 1), rf(B): (0x118, 2), "?OuterClass@K": (0x108, 3)})
    assert [p for p, _ in r._record_bracket(rf(X), 9)] == [0x110]       # 0x108 is held: 0x110
    setup({rf(A): (0x100, 1), rf(B): (0x120, 2), "?OuterClass@K": (0x108, 3)})
    assert r._record_bracket(rf(X), 9) == []                             # two free slots
    setup({rf(A): (0x100, 1), rf(B): (0x110, 2), rf(X): (0x108, 9)})
    assert [p for p, _ in r._record_bracket(rf(X), 9)] == [0x108]       # its own observation is no claim
    assert r._record_bracket(rf(A), 9) == []                             # an end of the run
    assert r._record_bracket("?OuterClass@?1??Z_Construct_UClass_C@@YAPEAVUClass@@XZ@4PEAV2@EA", 9) == []
    # The runs are built from all three kinds of records, in one order per object.
    r2 = Resolver.__new__(Resolver)
    r2.symbol_objects = {"?Z_Construct_UEnum_P_E@@YAPEAVUEnum@@XZ": "u", "?Z_Construct_UFunction_C_F@@YAPEAVUFunction@@XZ": "u",
                         "?Z_Construct_UScriptStruct_FS@@YAPEAVUScriptStruct@@XZ": "u"}
    import compare as _c
    real = _c.REPO_ROOT
    try:
        import tempfile, json as _j, pathlib
        tmp = pathlib.Path(tempfile.mkdtemp())
        (tmp / "analysis").mkdir()
        recs = {Resolver._RECORD_KINDS[0][1].format("Z_Construct_UFunction_C_F"): ["0x00000200", "x"],
                Resolver._RECORD_KINDS[1][1].format("Z_Construct_UEnum_P_E"): ["0x00000100", "x"],
                Resolver._RECORD_KINDS[2][1].format("Z_Construct_UScriptStruct_FS"): ["0x00000300", "x"]}
        (tmp / "analysis" / "uht-creator-symbols.json").write_text(_j.dumps({"symbols": recs}), encoding="utf-8")
        _c.REPO_ROOT = tmp
        r2.observations, r2.by_addr, r2._name_index = {}, {}, None
        r2._record_bracket("none", None)
    finally:
        _c.REPO_ROOT = real
    assert r2._record_runs[rf("Z_Construct_UFunction_C_F")] == (
        "?ReturnEnum@?1??Z_Construct_UEnum_P_E@@YAPEAVUEnum@@XZ@4PEAV2@EA",
        "?ReturnStruct@?1??Z_Construct_UScriptStruct_FS@@YAPEAVUScriptStruct@@XZ@4PEAV2@EA")
    print("record-bracketed slots: ok")


def test_rigid_successor() -> None:
    from compare import rigid_successor
    oc = lambda c: f"?OuterClass@?1??Z_Construct_UClass_{c}@@YAPEAVUClass@@XZ@4PEAV2@EA"
    psc = lambda c: f"?PrivateStaticClass@?1??GetPrivateStaticClass@{c}@@CAPEAVUClass@@XZ@4PEAV3@EA"
    rf = lambda f: f"?ReturnFunction@?1??{f}@@YAPEAVUFunction@@XZ@4PEAV2@EA"
    assert rigid_successor(oc("AActor"), psc("AActor"))
    assert not rigid_successor(oc("AActor"), psc("AActorB")) and not rigid_successor(psc("AActor"), oc("AActor"))
    assert rigid_successor(rf("Z_Construct_UFunction_AActor_Tick"), oc("AActor"))
    assert rigid_successor(rf("Z_Construct_UDelegateFunction_AActor_OnX__DelegateSignature"), oc("AActor"))
    assert not rigid_successor(rf("Z_Construct_UFunction_APawn_Tick"), oc("AActor"))
    assert not rigid_successor(rf("Z_Construct_UFunction_AActor_Tick"), rf("Z_Construct_UFunction_AActor_Walk"))
    print("rigid successors: ok")


def test_slot_elimination() -> None:
    from compare import Resolver
    r = Resolver.__new__(Resolver)
    block = {"unit": "U.1", "slot": 8, "symbols": ["A", "B", "C", "D"]}
    r.blocks = {m: block for m in block["symbols"]}

    def setup(obs: dict, other: dict | None = None):
        r.observations = {("obj", k): {v: {i + 10}} for i, (k, v) in enumerate(obs.items())}
        r.by_addr = {v: {("obj", k): {i + 10}} for i, (k, v) in enumerate(obs.items())}
        for k, v in (other or {}).items():
            r.observations[("obj", k)] = {v: {99}}
            r.by_addr.setdefault(v, {})[("obj", k)] = {99}
        r._name_index = None
    setup({"A": 0x100, "B": 0x108, "D": 0x118})                       # C fills the gap
    assert [p for p, _ in r._slot_elimination("C", None)] == [0x110]
    setup({"B": 0x108, "C": 0x110, "D": 0x118}, {"X": 0x120})            # A: 0x120 is someone else's
    assert [p for p, _ in r._slot_elimination("A", None)] == [0x100]
    setup({"B": 0x108, "C": 0x110, "D": 0x118})                           # either end: declined
    assert r._slot_elimination("A", None) == []
    setup({"A": 0x100, "B": 0x108, "D": 0x140})                           # B..D wide, no run info: declined
    assert r._slot_elimination("C", None) == []
    setup({"A": 0x100, "C": 0x110, "D": 0x120})                           # two gaps: declined
    assert r._slot_elimination("B", None) == []
    setup({"A": 0x100, "C": 0x110, "D": 0x118}, {"X": 0x108})            # the gap is someone else's
    assert r._slot_elimination("B", None) == []
    # Both ends free, but a class's PrivateStaticClass is observed just below: the block starts
    # directly above it, so A takes the lower end. Anything else there decides nothing.
    psc = "?PrivateStaticClass@?1??GetPrivateStaticClass@AOther@@CAPEAVUClass@@XZ@4PEAV3@EA"
    setup({"B": 0x108, "C": 0x110, "D": 0x118}, {psc: 0xF8})
    assert [p for p, _ in r._slot_elimination("A", None)] == [0x100]
    setup({"B": 0x108, "C": 0x110, "D": 0x118}, {"?ReturnStruct@?1??Z_Construct_UScriptStruct_FS@@YAPEAVUScriptStruct@@XZ@4PEAV2@EA": 0xF8})
    assert r._slot_elimination("A", None) == []
    # Clusters: a unit whose singletons sit in two places. Runs (.s<k> objects) are ascending
    # ranges of clusters; a member's cluster comes from its own run or the runs around it.
    sg = lambda n: f"?Singleton@?1??{n}_StaticEnum@@YAPEAVUEnum@@XZ@4PEAV2@EA"
    runs = {"P": 1, "Q": 1, "R": 2, "S": 3, "T": 3, "V": 4}
    block2 = {"unit": "U.2", "slot": 8, "symbols": [sg(n) for n in runs]}
    r.blocks = {m: block2 for m in block2["symbols"]}
    r.symbol_objects = {f"?{n}_StaticEnum@@YAPEAVUEnum@@XZ": f"Source/Generated/UHT/Unity/U.2.s{k}.gen.obj"
                        for n, k in runs.items()}
    setup({sg("P"): 0x200, sg("R"): 0x208, sg("S"): 0x400, sg("T"): 0x408, sg("V"): 0x410}, {"?Other@@3PEAXEA": 0x1F8})
    assert [p for p, _ in r._slot_elimination(sg("Q"), None)] == [0x210]   # run 1's cluster, its free end
    setup({sg("P"): 0x200, sg("Q"): 0x208, sg("R"): 0x210, sg("S"): 0x400, sg("V"): 0x410})
    assert [p for p, _ in r._slot_elimination(sg("T"), None)] == [0x408]   # a gap, whatever the cluster
    setup({sg("P"): 0x200, sg("Q"): 0x208, sg("R"): 0x210, sg("T"): 0x408, sg("V"): 0x410}, {psc: 0x3F8})
    assert [p for p, _ in r._slot_elimination(sg("S"), None)] == [0x400]   # after a PrivateStaticClass
    setup({sg("P"): 0x200, sg("Q"): 0x208, sg("S"): 0x400, sg("T"): 0x408, sg("V"): 0x410})
    assert r._slot_elimination(sg("R"), None) == []                        # between clusters, 4 free ends
    setup({sg("P"): 0x400, sg("Q"): 0x408, sg("R"): 0x200, sg("T"): 0x208, sg("V"): 0x210})
    assert r._slot_elimination(sg("S"), None) == []                        # runs out of order
    r.blocks = {m: block for m in block["symbols"]}
    print("slot elimination: ok")


def test_locate() -> None:
    """locate.py: relocation fields are wildcards, every other byte must agree, 16-byte steps."""
    import locate
    body = bytes([0x48, 0x8B, 0x05, 0, 0, 0, 0, 0xC3])           # mov rax, [rip+rel32]; ret
    mask = bytearray([0, 0, 0, 1, 1, 1, 1, 0])                    # the rel32 is a relocation field
    region = bytearray(0x40)
    region[0x10:0x18] = bytes([0x48, 0x8B, 0x05, 1, 2, 3, 4, 0xC3])   # other displacement: a hit
    region[0x30:0x38] = bytes([0x48, 0x8B, 0x0D, 1, 2, 3, 4, 0xC3])   # other register: no hit
    region[0x21:0x29] = body                                      # not 16-byte aligned: skipped
    assert locate.locate(bytes(region), 0x1000, body, mask) == [0x1010]
    # The indexed form: same-length .pdata bodies, relocation fields as wildcards.
    ix = locate.PdataIndex.__new__(locate.PdataIndex)
    ix.by_len = {8: [(0x2000, bytes([0x48, 0x8B, 0x05, 9, 9, 9, 9, 0xC3])),
                     (0x3000, bytes([0x48, 0x8B, 0x0D, 9, 9, 9, 9, 0xC3]))],
                 9: [(0x4000, body + b"\xcc")]}
    assert ix.find(body, mask) == [0x2000]
    assert ix.find(body + b"\x90", mask + bytearray(1)) == []
    print("locate: ok")


def test_engine_map() -> None:
    """tools/engine/map.py: relocation targets in the reference, and compact undecorated names."""
    sys.path.insert(0, str(REPO_ROOT / "tools" / "engine"))
    import map as M
    cand = bytes([0xE8, 0, 0, 0, 0])                       # call rel32, addend 0
    ref = bytes([0xE8]) + (0x100 - 5).to_bytes(4, "little", signed=True)
    assert M.ref_target("REL32", cand, ref, 1, 0x1000, 0x140000000) == 0x1100
    assert M.ref_target("ADDR64", bytes(8), (0x140001234).to_bytes(8, "little"), 0, 0, 0x140000000) == 0x1234
    assert M.compact_name("public: int __cdecl FString::Find(wchar_t const * __ptr64,enum ESearchCase::Type)"
                          "const __ptr64") == "FString::Find"
    assert M.compact_name("private: void __cdecl TArray<FString,FDefaultAllocator>::ResizeGrow(int) __ptr64") \
        == "TArray<FString,FDefaultAllocator>::ResizeGrow"
    assert M.compact_name("void __cdecl `dynamic initializer for 'GFoo''(void)") == "dynamic initializer for GFoo"
    print("engine map: ok")


def test_known_pointers() -> None:
    """compare.Resolver._known_pointers: a vtable is where its exact slots' pointers are, at
    their offsets, if there is exactly one such place; a slot inside the entry under test is
    not used."""
    from types import SimpleNamespace as NS
    import compare
    base = 0x140000000
    r = compare.Resolver.__new__(compare.Resolver)
    r.img = NS(image_base=base, sections=[NS(rva=0x1000, vsize=0x10000)])
    f1, f2 = base + 0x1100, base + 0x1200
    # .rdata at 0x20000: one vtable [f1, f2] at 0x20010, and f1 alone (another class) at 0x20040.
    hay = bytearray(0x80)
    hay[0x10:0x18], hay[0x18:0x20] = f1.to_bytes(8, "little"), f2.to_bytes(8, "little")
    hay[0x40:0x48] = f1.to_bytes(8, "little")
    r.hay, r.hay_rva, r._pointers = bytes(hay), 0x20000, None
    r.dimg = NS(read=lambda rva, n: r.hay[rva - r.hay_rva:rva - r.hay_rva + n])
    r.functions = {"F1": (0x1100, "exact"), "F2": (0x1200, "exact")}
    r.entry_ranges = {7: (0x1200, 0x1300)}
    sec = NS(chars=0x40000040, data=bytes(16),
             relocs=[NS(kind="ADDR64", offset=0, symbol="F1"), NS(kind="ADDR64", offset=8, symbol="F2")])
    vt = NS(name="??_7X@@6B@", section=1, value=0, storage=2)
    obj = NS(sections=[sec], symbols=[vt], symbol=lambda n: vt if n == vt.name else None)
    assert r._known_pointers(obj, vt.name, None)[0][0] == 0x20010
    # Without F2 (the entry under test), F1 alone is at two places: nothing.
    assert r._known_pointers(obj, vt.name, 7) == []
    # Without F1 the first slot is unknown, so the start is not pinned: nothing.
    del r.functions["F1"]
    assert r._known_pointers(obj, vt.name, None) == []
    # A slot naming a weak external (??_E) holds its default (??_G) when that is exact.
    sec.relocs[0] = NS(kind="ADDR64", offset=0, symbol="??_EX@@UEAAPEAXI@Z")
    obj.weak_defaults = {"??_EX@@UEAAPEAXI@Z": "??_GX@@UEAAPEAXI@Z"}
    r.functions["??_GX@@UEAAPEAXI@Z"] = (0x1100, "exact")
    assert r._known_pointers(obj, vt.name, None)[0][0] == 0x20010
    r.functions["??_GX@@UEAAPEAXI@Z"] = (0x1300, "exact")              # a default that fits nowhere:
    assert r._known_pointers(obj, vt.name, None) == []                   # the rest is not pinned
    assert r._known_pointers(obj, vt.name, None, need_first=False)[0][0] == 0x20010   # F2 alone
    obj.weak_defaults = {}
    assert r._known_pointers(obj, vt.name, None) == []                   # no default: not pinned
    # In resolve(), a vtable's slots come before neighbours that agree on another place.
    r.functions["F1"] = (0x1100, "exact")
    r.known, r.data_cache, r.data_notes, r._literal_copies, r._groups = {}, {}, {}, {}, {}
    r._unobserved, r._literal_copy_sets, r.entry_addrs, r.by_addr = {}, {}, {}, {}
    sec.name, sec.data, sec.relocs[0] = ".rdata", bytes(32), NS(kind="ADDR64", offset=0, symbol="F1")
    nb = NS(name="n", section=1, value=16, storage=2)
    obj.symbols = [vt, nb]
    obj.symbol = lambda n: {vt.name: vt, "n": nb}.get(n)
    obj.data_layout = lambda: {".rdata": [(vt.name, 0, 2), ("n", 16, 2)]}
    r.observations, r.entry_names = {"n": {0x30010: {3}}}, {3: "G"}     # n says 0x30000
    got = r.resolve(obj, "o", vt.name, exclude=None)
    assert [g[0] for g in got] == [0x20010] and "own slots" in got[0][1], got
    print("known pointers: ok")


def test_engine_lines() -> None:
    """tools/engine/overlay.py and lines.py: __LINE__ fields, and #line directives that give
    every known line its original number without landing in macro arguments, comments or
    another preprocessor branch."""
    sys.path.insert(0, str(REPO_ROOT / "tools" / "engine"))
    import lines as Lm
    import overlay as O
    # mov r8d, 775 / the same with file 2's offset; a call's rel32 is the same in both.
    a = bytes([0x41, 0xB8]) + (775).to_bytes(4, "little") + bytes([0xE8, 1, 2, 3, 4])
    b = bytes([0x41, 0xB8]) + (3 * Lm.OFFSET + 775).to_bytes(4, "little") + bytes([0xE8, 1, 2, 3, 4])
    assert Lm.line_fields(a, b, 3) == ([(2, 2, 775)], True)
    assert Lm.line_fields(a, b, 2) == ([], False)          # no third file: not a line field
    c = bytes([0x41, 0xB8]) + (775).to_bytes(4, "little") + bytes([0xE8, 9, 2, 3, 4])
    assert Lm.line_fields(a, c, 3)[1] is False            # any other difference is reported
    src = "\n".join([
        "#include \"A.h\"",                  # 1
        "void F()",                         # 2
        "{",                                # 3
        "\tLOG(1);",                        # 4
        "}",                                # 5
        "/* a comment",                     # 6
        "   spanning lines */",             # 7
        "void G()",                         # 8
        "{",                                # 9
        "#if WITH_X",                       # 10
        "\tX();",                           # 11
        "#endif",                           # 12
        "\tLOG(Fatal,",                     # 13
        "\t\tTEXT(\"(\"));",                # 14: the macro ends here: __LINE__ is 14
        "}",                                # 15
    ])
    safe, depth, boundary, region = O.scan(src)
    assert not safe[7] and not safe[14] and safe[13] and safe[8]
    assert depth[11] == 1 and region[11] != region[13] and region[13] == region[8]
    cons = [(4, 4), (14, 20)]
    first, inserts, dropped = O.plan(cons, src)
    assert not dropped and all(O.number(L, first, inserts) == R for L, R in cons)
    assert inserts == [(8, 14)]                            # between the functions, after the comment
    first, inserts, dropped = O.plan([(4, 2)], src)        # not before line 1 or 2: they would be < 1
    assert (first, inserts) == (1, [(3, 1)]) and O.number(4, first, inserts) == 2
    x = REPO_ROOT / "Engine" / "Source" / "X.cpp"
    text = O.overlay_text(x, src, 1, [(8, 14)], O.reference_file(x))
    assert text.startswith('#line 1 "D:\\\\Build\\\\++FN25\\\\Sync\\\\Engine\\\\Source\\\\X.cpp"\n')
    assert "\n#line 14\nvoid G()" in text
    assert O.original_file(x) == str(x).replace("\\", "\\\\")
    # Files whose numbers do not change are compiled as they are.
    num = O.final_numbering({"Engine/Source/X.cpp": [(4, 4)]})
    assert num(0, REPO_ROOT / "Engine" / "Source" / "Y.cpp") is None
    print("engine lines: ok")


def test_engine_definitions() -> None:
    """tools/engine/build.py: a project definition replaces UBT's; one UBT does not write goes
    before the wrapper's first definition, ahead of its includes; the reference's target keeps
    native delegates inline."""
    sys.path.insert(0, str(REPO_ROOT / "tools" / "engine"))
    import build as Bld
    import ue_target as UT
    src = "// PCH\n#define A 1\n#define B 0\n#include \"X.h\"\n"
    got = Bld.apply_definitions(src, {"B": "1", "C": "0"})
    assert got == "// PCH\n#define C 0\n#define A 1\n#define B 1\n#include \"X.h\"\n", got
    assert Bld.apply_definitions("x\r\n#define A 1\r\n", {"C": "0"}) == "x\r\n#define C 0\r\n#define A 1\r\n"
    assert UT.PROJECT_DEFINITIONS["USE_SMALL_DELEGATES"] == UT.PROJECT_DEFINITIONS["USE_SMALL_MULTICAST_DELEGATES"] == "0"
    print("engine definitions: ok")


def test_engine_layout() -> None:
    """tools/engine/layout.py: line patches replace one line for one and refuse a line that
    changed; include roots and their ancestors map into the mirror; a mirrored file without
    patches is the original byte for byte (no #line: it would reorder MSVC's static data)."""
    sys.path.insert(0, str(REPO_ROOT / "tools" / "engine"))
    import layout as L
    assert L.line_hash("\tvirtual void F();  ") == L.line_hash("virtual void F();")
    saved = L.PATCHES
    try:
        L.PATCHES = {"Runtime/A/Public/X/Y.h": {2: (L.line_hash("virtual void F();"), "")},
                     "Runtime/B/Classes/Z.h": {1: (L.line_hash("x"), "y")},
                     "Runtime/A/Private/C.cpp": {1: (L.line_hash("x"), "y")}}
        assert L.patch_text("Runtime/A/Public/X/Y.h", "a\r\n\tvirtual void F();\r\nb") == "a\r\n\r\nb"
        try:
            L.patch_text("Runtime/A/Public/X/Y.h", "a\nvirtual void G();\nb")
            raise AssertionError("a changed line was patched")
        except SystemExit:
            pass
        assert L.roots() == ["Runtime/A/Public", "Runtime/B/Classes"]
        assert L.mirrored_root("Runtime\\A\\Public") == "Runtime/A/Public"
        assert L.mirrored_root("Runtime\\A\\Private") is None
        assert L.holds_mirrored_root("Runtime") and L.holds_mirrored_root(".")
        assert not L.holds_mirrored_root("Developer") and not L.holds_mirrored_root("Runtime\\A\\Public")
        assert L.mirror_path("Runtime\\A\\Public") == L.MIRROR / "Runtime" / "A" / "Public"
        assert L.replacement(["\tvirtual void F();", "x"], 1, L.DEVIRTUALIZE) == "\tvoid F();"
        assert L.replacement(["a;", "  b;"], 1, (2, "c;")) == "b; c;"
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "Y.h"
            f.write_bytes(b"\xef\xbb\xbf#pragma once\r\nint a;\r\n")
            assert L.mirrored_file(f) == f.read_bytes()       # not patched: copied as it is
        # A patched Private header makes its Private directory a root. The module's .cpp files
        # there are overlaid with their own numbers, and their quote includes name the mirror.
        import overlay as O
        L.PATCHES = {"Runtime/D3D11RHI/Private/D3D11RHIPrivate.h": {1: (L.line_hash("x"), "y")}}
        assert L.roots() == ["Runtime/D3D11RHI/Private"]
        assert L.mirrored_root("Runtime\\D3D11RHI\\Private\\Windows") == "Runtime/D3D11RHI/Private"
        cpp = L.T.ENGINE_SOURCE / "Runtime" / "D3D11RHI" / "Private" / "D3D11RHI.cpp"
        assert O.final_numbering({})(0, cpp) == (1, [], O.original_file(cpp))
        assert O.final_numbering({})(0, L.T.ENGINE_SOURCE / "Runtime" / "Core" / "Private" / "X.cpp") is None
        L.PATCHES = {"Runtime/A/Inc/Z.h": {1: (L.line_hash("x"), "y")}}
        try:
            L.roots()
            raise AssertionError("a header outside Public, Classes and Private was given a root")
        except SystemExit:
            pass
        # A Blank entry empties a run of lines, checked by one hash over the run; generated
        # files are keyed below Engine/Intermediate, and a patched .gen.cpp is overlaid.
        gen = L.GENERATED + "Build/Win64/UE4/Inc/A/X.gen.cpp"
        L.PATCHES = {gen: {2: (L.block_hash(["a", " b"]), L.Blank(3)), 5: (L.line_hash("e"), "")}}
        assert L.patch_text(gen, "x\na\r\nb\nd\ne") == "x\n\r\n\nd\n"
        for bad in ("x\na\nc\nd\ne", "x\na"):
            try:
                L.patch_text(gen, bad)
                raise AssertionError("a changed run was blanked")
            except SystemExit:
                pass
        L.PATCHES = {gen: {2: (L.block_hash(["a", "b"]), L.Blank(3)), 3: (L.line_hash("b"), "")}}
        try:
            L.patch_text(gen, "x\na\nb")
            raise AssertionError("overlapping entries were applied")
        except SystemExit:
            pass
        src = L.T.ENGINE / "Intermediate" / "Build" / "Win64" / "UE4" / "Inc" / "A" / "X.gen.cpp"
        assert L.engine_rel(src) == gen and L.source_path(gen) == src
        assert L.engine_rel(L.T.ENGINE_SOURCE / "Runtime" / "A.cpp") == "Runtime/A.cpp"
        assert L.engine_rel(L.T.ROOT / "Other" / "A.cpp") is None
        assert O.is_engine_source(src) and O.final_numbering({})(0, src) == (1, [], O.original_file(src))
        assert not O.is_engine_source(src.with_name("Y.gen.cpp"))     # not patched: as it is
        assert L.roots() == []
        L.PATCHES = {L.GENERATED + "Build/Win64/UE4/Inc/A/X.generated.h": {1: (L.line_hash("x"), "y")}}
        try:
            L.roots()
            raise AssertionError("a generated header was given a root")
        except SystemExit:
            pass
    finally:
        L.PATCHES = saved
    print("engine layout: ok")


def test_data_section_blocks() -> None:
    """resolve_data_symbol: blocks of DATA_SECTION_MIN+ bytes are also searched in .data."""
    from types import SimpleNamespace as NS
    import symbols_auto
    table = bytes(range(64))
    small = bytes(range(100, 116))
    sec = NS(chars=0xC0000040 | (5 << 20), data=table + small, relocs=[])     # .data, 16-aligned
    obj = NS(sections=[sec], symbols=[NS(name="?T@@3PAMA", section=1, value=0, storage=2),
                                      NS(name="?S@@3PAMA", section=1, value=64, storage=2)])
    rdata = bytes(32)
    data = bytes(16) + table + bytes(16) + small
    # Only in .data: found there with the extra haystack, not without it.
    assert symbols_auto.resolve_data_symbol(obj, "?T@@3PAMA", rdata, 0x1000)[0] is None
    assert symbols_auto.resolve_data_symbol(obj, "?T@@3PAMA", rdata, 0x1000, data, 0x8000)[0] == 0x8010
    # A 16-byte block is below the minimum: .data is not searched for it.
    assert symbols_auto.resolve_data_symbol(obj, "?S@@3PAMA", rdata, 0x1000, data, 0x8000)[0] is None
    # Uniqueness counts both haystacks.
    assert symbols_auto.resolve_data_symbol(obj, "?T@@3PAMA", table, 0x1000, data, 0x8000)[0] is None
    print("data-section blocks: ok")


def main() -> int:
    test_data_section_blocks()
    test_locate()
    test_engine_map()
    test_engine_lines()
    test_engine_definitions()
    test_engine_layout()
    test_known_pointers()
    test_native_array_runs()
    test_slot_elimination()
    test_rigid_successor()
    test_record_bracket()
    test_package_bracket()
    test_secrel_fields()
    test_own_labels()
    test_pooled_constants()
    test_split_objects()
    test_accessor_mangling()
    test_accessor_shapes()
    test_match_queue()
    test_unwind()
    test_local_prediction()
    test_section_relative_runs()
    test_section_relative_tiebreaks()
    test_literals()
    test_leave_one_out()
    test_literal_elimination()
    test_folded_and_code_run()
    test_exec_thunks()
    test_vtable_store()
    test_uht_parameters()
    test_staticenum_layout()
    test_vector_constants()
    test_interface_classes()
    if not DEFAULT_REFERENCE.exists():
        print("reference EXE not present: skipping manifest verification")
        return 0
    run(str(HERE / "compare.py"), "--build", "--check", "--quiet")
    run(str(REPO_ROOT / "tools" / "progress" / "generate.py"), "--verify")
    print("selftest: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
