"""Virtual slots and exec thunks for Classes.gen.h (used by tools/codegen/uht_classes.py).

Vtable model. analysis/vtables.json names slots of class vtables from virtual natives and
says which class introduces each one. Each class declares its new slots in order: the
introduced ones by name and the gaps as placeholders, `virtual void FNGC_VSlot_0x<offset>()`.
MSVC lays out single-inheritance vtables in declaration order, so a call through a declared
slot compiles to `call [vtbl+offset]` as in the reference. The root class becomes polymorphic
(its destructor is slot 0, as UObjectBase's is) and its opaque member shrinks by the vptr.
Only the slot indexes are modelled, not the functions' bodies or the classes' other virtuals.

Signatures. A slot is declared by name only when its UFunction's full signature is known:
every parameter and the return value of a type tools/codegen/uht_props.py supports (bool,
integers, floating point, uint8 without an enum, FName, pointers to reflected classes).
<Name>_Validate returns bool. Other named slots are placeholders, with the name in a comment.

Exec thunks. For a UFunction whose thunk only calls declared virtual slots, the thunk is
written as UHT 4.20 writes it (DECLARE_FUNCTION in the RPC wrappers). UHT defines it inline
in the class body. Here it is defined out of line in the class's IMPLEMENT_CLASS fragment:
defining only some of a TU's thunks inline changed the order in which MSVC emitted other
functions' static locals (two StaticEnum singletons in CommonUI.3 swapped), breaking layout
predictions that hold with no thunks or out-of-line ones. A body the linker folded for
several UFunctions is defined in each class and has one manifest entry, under the first
class by name:

    P_GET_<macro>(<type>,Z_Param_<Name>);   (per parameter, in declaration order)
    P_FINISH;
    P_NATIVE_BEGIN;
    [if (!P_THIS->F_Validate(<args>)) { RPC_ValidateFailed(TEXT("F_Validate")); return; }]
    [*(Ret*)Z_Param__Result=]P_THIS->CppImplName(<args>);
    P_NATIVE_END;
"""
from __future__ import annotations

import json
import re
import struct
import sys
from collections import defaultdict
from pathlib import Path

import capstone

import uht_accessors
import uht_layouts
import uht_props

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
import natives  # noqa: E402  (tools/analysis/natives.py: the exec thunk walker)

_MD = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
_MD.detail = True

ROOT = Path(__file__).resolve().parents[2]
VTABLES = ROOT / "analysis" / "vtables.json"
NATIVES = ROOT / "analysis" / "native-implementations.json"
CREATOR_SYMBOLS = ROOT / "analysis" / "uht-creator-symbols.json"
ENUM_MANIFEST = ROOT / "analysis" / "functions-uht-enums.json"
ENUM_SYMBOLS = ROOT / "analysis" / "uht-enum-symbols.json"
STRUCT_MANIFEST = ROOT / "analysis" / "functions-uht-structs.json"

FUNC_NET, FUNC_NETVALIDATE, FUNC_CONST = 0x40, 0x80000000, 0x40000000
CLASS_INTERFACE = 0x00004000            # EClassFlags
CONSTRUCT_USCRIPTSTRUCT = 0x0138FA20    # UE4CodeGen_Private::ConstructUScriptStruct (see docs/STATUS.md)
LEAF_LIMIT = 64


def funcparams(syms: dict, cls: str, ufunction: str) -> int | None:
    rec = syms.get(f"?FuncParams@?4??Z_Construct_UFunction_{cls}_{ufunction}@@YAPEAVUFunction@@XZ@4UFFunctionParams@UE4CodeGen_Private@@B")
    return int(rec[0], 16) if rec else None


def strings_by_reference(dimg, base: int, rec: int, exec_rva: int, rfs: dict) -> bool | None:
    """Whether the UFunction's flagless FString parameters are 'const FString&' (True) or
    by value (False); None if the reference does not decide it.

    RPC parameters must be const references (HeaderParser). Otherwise the reference thunk
    shows it: a by-value FString is copy-constructed before the native call, TArray's
    CopyToEmpty calling ResizeForCopy and memcpy, while a const reference passes the local's
    address. So the direct calls between P_FINISH and the first virtual native call number
    two per by-value string, none for references."""
    n = uht_props.plain_strings(dimg, base, rec)
    if n == 0:
        return False
    fflags = struct.unpack("<I", dimg.read(rec + 0x20, 4))[0]
    if fflags & FUNC_NET:
        return True
    t = natives.Thunk(_MD, dimg, exec_rva, rfs[exec_rva].end if exec_rva in rfs else None)
    native = next((c["at"] for c in t.calls if c["post"] and c["kind"] == "virtual"), None)
    if native is None:
        return None
    copies = sum(1 for c in t.calls if c["post"] and c["kind"] == "direct" and c["at"] < native)
    return True if copies == 0 else False if copies == 2 * n else None


_MD_DETAIL = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
_MD_DETAIL.detail = True


def byte_enum_form(dimg, exec_rva: int, rfs: dict, n_params: int, has_ret: bool) -> tuple[bool, bool] | None:
    """Whether the native declares its by-value byte-enum parameters and its byte-enum return
    as TEnumAsByte<E> (True) or the raw enum (False); None if the reference does not decide it.

    The thunk text is the same either way; the call differs. TEnumAsByte has a user-provided
    copy constructor, so MSVC passes a by-value one as the address of a byte copy and returns
    one through a hidden pointer, which the thunk reads back through rax. A raw enum travels
    in a register. So: in the window between the last call before the native call (the
    StepCompiledIn calls) and that call, count stack bytes stored whose address is also taken;
    and after the call, see whether the result is read as byte ptr [rax] or stored from al.
    The same rule as strings_by_reference: the thunk's call setup shows the declared form."""
    from capstone import x86
    end = rfs[exec_rva].end if exec_rva in rfs else None
    t = natives.Thunk(_MD, dimg, exec_rva, end)
    call = next((c for c in t.calls if c["post"] and c["kind"] == "virtual"), None)
    if call is None:
        # A direct native (no virtual call at all): its call is the first one after P_FINISH.
        call = next((c for c in t.calls if c["post"] and c["kind"] == "direct"), None)
    if call is None:
        return None
    ins = list(_MD_DETAIL.disasm(dimg.read(exec_rva, (end or exec_rva + LEAF_LIMIT) - exec_rva), exec_rva))
    params = False
    if n_params:
        before = [i for i in ins if i.address < call["at"]]
        last = max((k for k, i in enumerate(before) if i.mnemonic in ("call", "jmp")), default=-1)
        stores, leas = set(), set()
        frame = (x86.X86_REG_RSP, x86.X86_REG_RBP)
        for i in before[last + 1:]:
            ops = i.operands
            if (i.mnemonic == "mov" and len(ops) == 2 and ops[0].type == x86.X86_OP_MEM and ops[0].size == 1
                    and ops[1].type == x86.X86_OP_REG and ops[0].mem.base in frame):
                stores.add((ops[0].mem.base, ops[0].mem.disp))
            if i.mnemonic == "lea" and len(ops) == 2 and ops[1].type == x86.X86_OP_MEM and ops[1].mem.base in frame:
                leas.add((ops[1].mem.base, ops[1].mem.disp))
        passed = len(stores & leas)
        if passed not in (0, n_params):
            return None
        params = passed == n_params
    ret = False
    if has_ret:
        ret = None
        for i in [i for i in ins if i.address > call["at"]][:4]:
            text = f"{i.mnemonic} {i.op_str}"
            if i.mnemonic == "movzx" and "byte ptr [rax]" in text:
                ret = True
                break
            if i.mnemonic == "mov" and text.endswith(", al"):
                ret = False
                break
        if ret is None:
            return None
    return params, ret


def ret_text(sig: dict) -> str:
    """A native's declared return type: void, T, or const T& (returns_reference)."""
    if not sig["ret"]:
        return "void"
    return f"const {sig['ret']}&" if sig.get("ret_ref") else sig["ret"]


def returns_reference(dimg, exec_rva: int, rfs: dict) -> bool | None:
    """Whether a parameterless native that returns a class type declares it `const T&` (True) or
    by value (False); None if the reference does not decide it.

    UHT accepts a const reference return (AActor::GetTransform, `const FTransform&`) and the thunk
    text is the same either way: *(T*)Z_Param__Result=P_THIS->F(). The call differs. A member
    function returns a class type by value through a hidden pointer in rdx (rcx is this); a
    reference comes back in rax with rdx untouched. So: between the last call before the native
    call and that call, see whether rdx is written."""
    from capstone import x86
    end = rfs[exec_rva].end if exec_rva in rfs else None
    t = natives.Thunk(_MD, dimg, exec_rva, end)
    call = next((c for c in t.calls if c["post"] and c["kind"] == "virtual"), None)
    if call is None:
        return None
    ins = list(_MD_DETAIL.disasm(dimg.read(exec_rva, (end or exec_rva + LEAF_LIMIT) - exec_rva), exec_rva))
    before = [i for i in ins if i.address < call["at"]]
    last = max((k for k, i in enumerate(before) if i.mnemonic in ("call", "jmp")), default=-1)
    rdx = (x86.X86_REG_RDX, x86.X86_REG_EDX, x86.X86_REG_DX, x86.X86_REG_DL)
    for i in before[last + 1:]:
        if i.operands and i.operands[0].type == x86.X86_OP_REG and i.operands[0].reg in rdx \
                and i.mnemonic not in ("cmp", "test"):
            return False
    return True


def signature(dimg, base: int, syms: dict, names, cls: str, ufunction: str, exec_rva: int, rfs: dict) -> dict | None:
    """The UFunction's parameters (uht_props.function_signature) and constness, or None."""
    rec = funcparams(syms, cls, ufunction)
    if rec is None:
        return None
    by_ref = strings_by_reference(dimg, base, rec, exec_rva, rfs)
    if by_ref is None:
        return None
    nprops, props = uht_props._props(dimg, rec)
    n_enum, enum_ret = uht_props.byte_enums(uht_props.decode(dimg, base, props, nprops) if nprops else [], names, base)
    form = (False, False)
    if n_enum or enum_ret:
        form = byte_enum_form(dimg, exec_rva, rfs, n_enum, enum_ret)
        if form is None:
            return None
    sig = uht_props.function_signature(dimg, base, rec, names, by_ref, form)
    if sig is not None:
        sig["const"] = bool(sig["flags"] & FUNC_CONST)
        ret = sig["ret"]
        if ret and not sig["params"] and ret[0] in "FT" and not ret.startswith("TEnumAsByte<"):
            sig["ret_ref"] = returns_reference(dimg, exec_rva, rfs) is True
    return sig


def enum_info(dimg, base: int) -> dict[int, dict]:
    """Z_Construct_UEnum_* RVA -> UEnum name, UEnum::ECppForm and C++ type, read from the enum's
    FEnumParams (NameUTF8 +0x10, CppForm +0x28, CppTypeUTF8 +0x30)."""
    ctors = json.loads(ENUM_MANIFEST.read_text(encoding="utf-8"))["functions"]
    syms = json.loads(ENUM_SYMBOLS.read_text(encoding="utf-8"))["symbols"]
    out = {}
    for e in ctors:
        rec = syms.get(f"?EnumParams@?4??{e['name']}@@YAPEAVUEnum@@XZ@4UFEnumParams@UE4CodeGen_Private@@B")
        if rec is None:
            continue
        r = int(rec[0], 16)
        name, form, cpp = struct.unpack("<16xQ16xB7xQ", dimg.read(r, 0x38))
        out[int(e["start_rva"], 16)] = {"name": _cstr(dimg, base, name), "form": form, "cpp": _cstr(dimg, base, cpp)}
    return out


class StructInfo(dict):
    """Z_Construct_UScriptStruct_* RVA -> (name, SizeOf, AlignOf) from the FStructParams its
    `lea rdx` passes to ConstructUScriptStruct (NameUTF8 +0x18, SizeOf +0x28, AlignOf +0x30)."""

    def __init__(self, dimg, base: int):
        super().__init__()
        self.dimg, self.base = dimg, base

    def __missing__(self, rva: int):
        val = None
        code = self.dimg.read(rva, 0x40)
        i = code.find(b"\x48\x8d\x15")                # lea rdx, [rip+FStructParams]
        # Then lea rcx, [rip+ReturnStruct] and the call: decoded by position, since a displacement
        # may itself contain an E8 byte.
        if i >= 0 and code[i + 7:i + 10] == b"\x48\x8d\x0d" and code[i + 14:i + 15] == b"\xe8":
            rec = rva + i + 7 + struct.unpack_from("<i", code, i + 3)[0]
            call = i + 14
            target = rva + call + 5 + struct.unpack_from("<i", code, call + 1)[0]
            if target == CONSTRUCT_USCRIPTSTRUCT:
                name, size, align = struct.unpack("<24xQ8xQQ", self.dimg.read(rec, 0x38))
                val = (_cstr(self.dimg, self.base, name), size, align)
        self[rva] = val
        return val

    def get(self, rva, default=None):
        v = self[rva]
        return default if v is None else v


def _cstr(dimg, base: int, va: int) -> str:
    return dimg.read(va - base, 256).split(b"\0")[0].decode()


def function_end(dimg, rfs: dict, rva: int) -> int:
    """End of a function with a .pdata entry, following contiguous chained fragments (the
    shrink-wrapped tail of, for example, FText's release)."""
    from unwind import UNW_FLAG_CHAININFO, parse_unwind
    img = dimg.original
    end = rfs[rva].end
    while end in rfs and parse_unwind(img, rfs[end].unwind).flags & UNW_FLAG_CHAININFO:
        end = rfs[end].end
    return end


def leaf_end(md, dimg, rva: int) -> int | None:
    """End of a leaf thunk: just after its first unconditional exit."""
    for ins in md.disasm(dimg.read(rva, LEAF_LIMIT), rva):
        if ins.mnemonic in ("jmp", "ret"):
            return ins.address + ins.size
    return None


CLASS_BODY_NAMES = {"Super", "ThisClass", "WithinClass", "StaticClass", "StaticPackage", "StaticClassCastFlags",
                    "StaticConfigName", "StaticClassFlags", "GetPrivateStaticClass", "AddReferencedObjects",
                    "__DefaultConstructor"}
CPP_KEYWORDS = set("""alignas alignof asm auto bool break case catch char class const constexpr const_cast
    continue decltype default delete do double dynamic_cast else enum explicit export extern false float for
    friend goto if inline int long mutable namespace new noexcept nullptr operator private protected public
    register reinterpret_cast return short signed sizeof static static_assert static_cast struct switch
    template this thread_local throw true try typedef typeid typename union unsigned using virtual void
    volatile wchar_t while""".split())


def prop_size(typenames, base: int, p: dict) -> int | None:
    """ElementSize of a non-bool property (a struct: its FStructParams SizeOf)."""
    t = p["type"]
    if t == "Struct":
        info = typenames.structs.get(p["func"] - base) if p["func"] else None
        return info[1] if info else None
    if t == "Enum":
        return uht_accessors.PROP_BYTES.get(p["inner"][0]["type"]) if p.get("inner") else None
    return uht_accessors.PROP_BYTES.get(t)


def place_properties(dimg, base: int, md, props: list[dict], lo: int, hi: int, have: dict, taken: set,
                     layouts, scope: str | None, typenames, stats, what: str) -> None:
    """Declare reflected properties at their offsets in [lo, hi) of a class or struct.

    have: offset -> member spec ("plain", type, name, size, "R"), ("bytes", label, name, size, "R")
    or ("bits", width, {bit: name}). A property is typed where layouts knows its C++ type at the
    property's element size and the offset is aligned for it (a static array: Type Name[N]);
    otherwise its name is declared over a byte array of its size. Skipped (left opaque): a name
    already taken, a bool not located, a property outside [lo, hi) or overlapping a member."""
    for p in sorted(props, key=lambda p: p["offset"]):
        name, t = p["name"], p["type"]
        if name in taken or name in CPP_KEYWORDS or not re.fullmatch(r"[A-Za-z_]\w*", name):
            stats[f"{what} left opaque: name taken"] += 1
            continue
        if t == "Bool":
            off = uht_accessors.bool_offset(dimg, base, p)
            if off is not None:
                spec, start, size = ("plain", "bool", name, 1, "R"), off, 1
            else:
                bit = uht_accessors.bitfield_bit(dimg, base, md, p)
                if bit is None:
                    stats[f"{what} left opaque: bool not located"] += 1
                    continue
                w = bit[1]
                start = bit[0] // 8 // w * w
                if any(o < start + w and start < o + (v[3] if v[0] != "bits" else v[1])
                       for o, v in have.items() if not (o == start and v[0] == "bits")):
                    stats[f"{what} left opaque: overlap"] += 1
                    continue
                cur = have.get(start)
                if cur is not None and (cur[0] != "bits" or cur[1] != w):
                    stats[f"{what} left opaque: overlap"] += 1
                    continue
                if not lo <= start < start + w <= hi:
                    stats[f"{what} left opaque: outside the own bytes"] += 1
                    continue
                have.setdefault(start, ("bits", w, {}))[2].setdefault(bit[0] - 8 * start, name)
                taken.add(name)
                stats[f"{what} bitfields declared"] += 1
                continue
        else:
            start = p["offset"]
            esize = prop_size(typenames, base, p)
            if esize is None:
                stats[f"{what} left opaque: size not known"] += 1
                continue
            # A static array (ArrayDim > 1) is declared as UHT's source has it: Type Name[N].
            dim = max(p["dim"], 1)
            size = esize * dim
            ctype = layouts.ctype(p, scope)
            lay = layouts.layout(ctype)
            if lay and lay[0] == esize and start % lay[1] == 0:
                spec = ("plain", ctype, name if dim == 1 else f"{name}[{dim}]", size, "R")
            else:
                label = ctype or (f"{p['func'] and typenames.structs.get(p['func'] - base, ('',))[0] or ''}"
                                  if t == "Struct" else "") or f"U{t}Property"
                spec = ("bytes", label, name, size, "R")
        if not lo <= start < start + size <= hi:
            stats[f"{what} left opaque: outside the own bytes"] += 1
            continue
        if any(o < start + size and start < o + (v[3] if v[0] != "bits" else v[1]) for o, v in have.items()):
            if have.get(start, (None, None, None))[:3] == spec[:3]:
                continue
            stats[f"{what} left opaque: overlap"] += 1
            continue
        have[start] = spec
        taken.add(name)
        stats[f"{what} declared ({'typed' if spec[0] == 'plain' else 'bytes'})"] += 1


def reflected_members(dimg, base: int, md, classes: dict, out_order: list[str], sup, class_props, typenames,
                      visible: dict, decls: dict, members: dict, stats, ctor_class: dict) -> dict:
    """Every reflected property of a class, declared at its offset in the class's own bytes, and
    the structs and delegate types those declarations use (tools/codegen/uht_layouts.py).

    Types: scalars, enums the header already declares or a shim models, object and class pointers,
    the shim types (TArray, FString, FText, FName, weak and soft object pointers, modelled structs),
    the generated structs and the declared delegate types; anything else is its name over a byte
    array of its size, its C++ type in the comment. Bytes no reflected property covers stay opaque.
    The pass adds no enum declarations."""
    known_enums = dict(typenames.used_enums)
    lay = uht_layouts.Layouts(dimg, base, md, typenames, ctor_class, known_enums, sup)
    eligible = [n for n in out_order
                if classes[n].get("decoded") and not classes[n].get("intrinsic") and classes[n].get("size")
                and not classes[n].get("no_reflected_members")]
    all_props = [class_props(n) for n in eligible]
    # The structs with registration fragments are defined here too: the fragments then use this
    # definition instead of their own opaque one (tools/codegen/uht_structs.py).
    frag = json.loads(STRUCT_MANIFEST.read_text(encoding="utf-8"))["functions"] if STRUCT_MANIFEST.exists() else []
    lay.collect(all_props, [int(e["start_rva"], 16) for e in frag])
    lay.declare_delegates()
    kinds = lay.delegate_kinds(all_props + [d["props"] for d in lay.defined.values()])
    # Structs first (their members may be other structs): each in its own bytes after its base.
    for sname, d in lay.defined.items():
        slo = lay.own_start(d)
        d["members"] = {}
        place_properties(dimg, base, md, d["props"], slo, d["size"], d["members"],
                         {sname, "StaticStruct"}, lay, None, typenames, stats, "struct members")
    for n in eligible:
        c = classes[n]
        s = sup(n)
        lo = classes[s].get("size") if s else 8
        hi = c["size"]
        if lo is None or lo >= hi:
            continue
        taken = {n} | CLASS_BODY_NAMES | set(visible.get(n, {})) | {f"StaticRegisterNatives{n}"}
        for line in decls.get(n, []):
            taken |= set(re.findall(r"(\w+)\(", line.split("//")[0]))
        have = members.setdefault(n, {})
        for (_, v) in list(have.items()):
            if v[0] == "plain":
                taken.add(v[2])
            elif v[0] == "bits":
                taken |= set(v[2].values())
        place_properties(dimg, base, md, class_props(n), lo, hi, have, taken, lay, n, typenames, stats,
                         "reflected members")
    # uht_props.parameter registers every enum it meets: keep the header's declarations and the
    # enums the members add, except those a shim or hand-written source defines.
    used = {k: v for k, v in typenames.used_enums.items() if k in known_enums or k not in lay.blocked_enums}
    typenames.used_enums.clear()
    typenames.used_enums.update(used)
    stats["layouts: enums declared for members"] += len(set(used) - set(known_enums))
    nested: dict[str, list[str]] = defaultdict(list)
    global_delegates = []
    for dname, rva in sorted((n, r) for n, rs in lay.delegate_names.items() for r in rs):
        d = lay.delegates[rva]
        # One declaration may stand for same-named delegates of several modules: any user decides.
        multicast = next((kinds[r] for r in d.get("shared_rvas", [rva]) if r in kinds), True)
        if d["outer"] is None:
            global_delegates.append(lay.delegate_line(d, multicast))
        else:
            nested[d["outer"]].append(lay.delegate_line(d, multicast, "\t"))
    for k, v in lay.stats.items():
        stats[f"layouts: {k}"] += v
    order = lay.struct_order()
    return {"struct_forwards": [f"class {i};" for i in sorted(lay.interfaces)] + [f"struct {n};" for n in order],
            "global_delegates": global_delegates,
            "structs": [lay.struct_text(n) for n in order],
            "nested_delegates": dict(nested),
            "struct_names": order,
            "struct_ops_symbols": lay.struct_ops_symbols}


def build(dimg, base: int, classes: dict, out_order: list[str], rfs: dict, md) -> dict:
    """Slot declarations, inline thunk definitions and manifest entries for Classes.gen.h."""
    vtj = json.loads(VTABLES.read_text(encoding="utf-8"))
    nat = json.loads(NATIVES.read_text(encoding="utf-8"))
    syms = json.loads(CREATOR_SYMBOLS.read_text(encoding="utf-8"))["symbols"]
    # Object properties' ClassFunc is Z_Construct_UClass_<C>_NoRegister, the same code as (folded
    # with) <C>::StaticClass; class constructors name the class too.
    ctor_class = {int(c["constructor"], 16): n for n, c in classes.items() if c.get("constructor")}
    ctor_class.update({int(c["static_class"], 16): n for n, c in classes.items() if c.get("static_class")})
    typenames = uht_props.Names(ctor_class, enum_info(dimg, base), StructInfo(dimg, base))

    def class_props(n: str) -> list[dict]:
        c = classes.get(n)
        if not c or not c.get("constructor"):
            return []
        if "props" not in c:
            c["props"] = []
            r = int(c["constructor"], 16)
            b = dimg.read(r, 0x30)
            i = b.find(b"\x48\x8d\x15")
            if i >= 0:
                rec = r + i + 7 + struct.unpack_from("<i", b, i + 3)[0]
                props, nprops = struct.unpack("<Qi", dimg.read(rec + 0x28, 12))
                if 0 < nprops < 4096:
                    c["props"] = uht_props.decode(dimg, base, props, nprops)
        return c["props"]

    # The structs Classes.gen.h defines with their members (tools/codegen/uht_layouts.py): the
    # signatures may use them too (P_GET_STRUCT, struct returns, TArray elements). The same
    # collection as reflected_members makes, so both agree on the set.
    early = uht_layouts.Layouts(dimg, base, md, typenames, ctor_class, dict(typenames.used_enums), lambda c: None)
    frag = json.loads(STRUCT_MANIFEST.read_text(encoding="utf-8"))["functions"] if STRUCT_MANIFEST.exists() else []
    early.collect([class_props(n) for n in out_order
                   if classes[n].get("decoded") and not classes[n].get("intrinsic") and classes[n].get("size")
                   and not classes[n].get("no_reflected_members")],
                  [int(e["start_rva"], 16) for e in frag])
    typenames.extra_structs = {d["name"][1:]: (d["size"], d["align"]) for d in early.defined.values()}
    uht_accessors.GENERATED_STRUCTS = set(early.defined)


    sigs: dict[tuple[str, str], dict] = {}
    intro = defaultdict(dict)          # introducing class -> slot -> (name, owner, ufunction)
    owner_of = {}
    for e in nat["virtual_natives"]:
        owner_of[(e["class"], e["name"].split("::", 1)[1])] = e
    for s in vtj["slots"]:
        e = owner_of.get((s["ufunction_class"], s["name"]))
        if e is None:
            continue
        intro[s["class"]][s["slot"]] = (s["name"], s["ufunction_class"], e["ufunction"])
        sig = signature(dimg, base, syms, typenames, e["class"], e["ufunction"], int(e["exec_rva"], 16), rfs)
        if sig is not None:
            if s["name"].endswith("_Validate"):
                sig = dict(sig, ret="bool")
            sigs[(s["ufunction_class"], s["name"])] = sig

    def sup(n: str) -> str | None:
        c = classes[n]
        s = c.get("super") if c.get("decoded") or c.get("intrinsic") else None
        return s if s and s != n and s in classes else None

    children = defaultdict(list)
    for n in out_order:
        if sup(n):
            children[sup(n)].append(n)

    # Which subtrees declare slots at all; their root becomes polymorphic.
    needs = {}
    for n in reversed(out_order):
        needs[n] = bool(intro.get(n)) or any(needs[k] for k in children[n])
    lower = {r["class"]: r["slots_lower"] for r in vtj["classes"]}

    declared: dict[str, int] = {}
    decls: dict[str, list[str]] = {}
    visible: dict[str, dict[str, int]] = {}    # class -> name -> slot, through its ancestors
    named_ok: set[tuple[str, str]] = set()      # (owner, CppImplName) declared by name
    roots_with_vptr = set()
    stats = defaultdict(int)
    for n in out_order:
        p = sup(n)
        have = declared.get(p, 0) if p else 0
        names = dict(visible.get(p, {})) if p else {}
        mine = intro.get(n, {})
        if not needs[n]:
            declared[n], visible[n], decls[n] = have, names, []
            continue
        top = max(mine) + 1 if mine else have
        if p is None:
            roots_with_vptr.add(n)
            top = max(top, lower.get(n) or 1)
        out = []
        for i in range(have, top):
            if p is None and i == 0:
                out.append(f"\tvirtual ~{n}();  // slot 0 (+0x0): the destructor, as UObjectBase's")
                continue
            if i in mine:
                name, owner, uf = mine[i]
                sig = sigs.get((owner, name))
                if sig is not None and name not in names:
                    decl = ", ".join(d for d, _, _ in sig["params"])
                    out.append(f"\tvirtual {ret_text(sig)} {name}({decl}){' const' if sig['const'] else ''};  "
                               f"// slot {i} (+0x{8 * i:X}), UFunction {owner}::{uf}")
                    names[name] = i
                    named_ok.add((owner, name))
                    stats["slots declared by name"] += 1
                    continue
                why = "signature not recovered" if sig is None else "name already declared above"
                out.append(f"\tvirtual void FNGC_VSlot_0x{8 * i:X}();  // slot {i}: {owner}::{name} ({why})")
                stats["named slots declared as placeholders"] += 1
                continue
            out.append(f"\tvirtual void FNGC_VSlot_0x{8 * i:X}();")
            stats["placeholder slots"] += 1
        declared[n], visible[n], decls[n] = top, names, out

    # Interfaces (CLASS_Interface). UHT declares an interface's native functions, and their exec
    # thunks, in the native I<Name> class (ThisClass), and UFunction::Invoke passes the thunk the
    # object's I<Name> address as Context. I<Name>'s vtable starts with GENERATED_IINTERFACE_BODY's
    # destructor and _getUObject; the call offsets natives.json records give the other slots.
    iface_slots: dict[str, dict[int, dict]] = defaultdict(dict)
    for e in nat["virtual_natives"]:
        c = classes.get(e["class"])
        if c and c.get("decoded") and c["flags"] & CLASS_INTERFACE:
            off = e["vtable_offset"]
            iface_slots[e["class"]][(int(off, 16) if isinstance(off, str) else off) // 8] = e
    interfaces = {}
    for n, slots in sorted(iface_slots.items()):
        iname = "I" + n[1:]
        out = [f"\tvirtual ~{iname}();  // slot 0 (+0x0), GENERATED_IINTERFACE_BODY",
               "\tvirtual UObject* _getUObject() const;  // slot 1 (+0x8)"]
        seen = set()
        for i in range(2, max(slots) + 1):
            e = slots.get(i)
            if e is None:
                out.append(f"\tvirtual void FNGC_VSlot_0x{8 * i:X}();")
                continue
            name = e["name"].split("::", 1)[1]
            sig = signature(dimg, base, syms, typenames, n, e["ufunction"], int(e["exec_rva"], 16), rfs)
            if sig is not None and name.endswith("_Validate"):
                sig = dict(sig, ret="bool")
            if sig is None or name in seen:
                out.append(f"\tvirtual void FNGC_VSlot_0x{8 * i:X}();  // slot {i}: {n}::{name} (signature not recovered)")
                stats["interface slots declared as placeholders"] += 1
                continue
            decl = ", ".join(d for d, _, _ in sig["params"])
            out.append(f"\tvirtual {ret_text(sig)} {name}({decl}){' const' if sig['const'] else ''};  "
                       f"// slot {i} (+0x{8 * i:X}), UFunction {n}::{e['ufunction']}")
            seen.add(name)
            named_ok.add((n, name))
            sigs[(n, name)] = sig
            stats["interface slots declared by name"] += 1
        interfaces[n] = {"name": iname, "decls": out}

    # Exec thunks whose every native call is a slot declared by name.
    by_owner = defaultdict(list)
    for e in nat["virtual_natives"]:
        by_owner[(e["exec_rva"], e["class"], e["ufunction"])].append(e)
    direct_execs = {e["exec_rva"] for e in nat["natives"]}
    # Thunks another manifest records already (an engine class's, compiled from the engine's own
    # generated code: tools/engine/) are not generated again: one entry per address.
    recorded = set()
    for f in sorted(ROOT.joinpath("analysis").glob("functions*.json")):
        if f.name not in ("functions-uht-exec.json", "functions-native-accessors.json"):
            recorded |= {e["start_rva"] for e in json.loads(f.read_text(encoding="utf-8"))["functions"]}
    thunks: dict[tuple[str, str], str] = {}
    entries, entry_at = [], {}
    for (exec_rva, cls, uf), es in sorted(by_owner.items()):
        if exec_rva in direct_execs:
            continue                   # also calls a native directly: its address is unresolved
        if f"0x{int(exec_rva, 16):08X}" in recorded:
            stats["exec thunks recorded by another manifest (not generated)"] += 1
            continue
        names = [e["name"].split("::", 1)[1] for e in es]
        if not all((cls, nm) in named_ok and names.count(nm) == 1 for nm in names):
            continue
        fflags = sigs[(cls, names[0])]["flags"]
        impl = next((nm for nm in names if not nm.endswith("_Validate")), None)
        val = next((nm for nm in names if nm.endswith("_Validate")), None)
        if impl is None or (val is not None) != bool(fflags & FUNC_NETVALIDATE) or len(names) != 1 + (val is not None):
            continue
        sig = sigs[(cls, impl)]
        ret, args = sig["store"], ",".join(a for _, _, a in sig["params"])
        body = [f"\t{line}" for _, line, _ in sig["params"]] + ["\tP_FINISH;", "\tP_NATIVE_BEGIN;"]
        if val:
            body += [f"\tif (!P_THIS->{val}({args}))", "\t{", f"\t\tRPC_ValidateFailed(TEXT(\"{val}\"));",
                     "\t\treturn;", "\t}"]
        body.append(f"\t{f'*({ret}*)Z_Param__Result=' if ret else ''}P_THIS->{impl}({args});")
        stats["exec thunks with parameters"] += bool(sig["params"])
        body.append("\tP_NATIVE_END;")
        r = int(exec_rva, 16)
        end = function_end(dimg, rfs, r) if r in rfs else leaf_end(md, dimg, r)
        if end is None:
            continue
        owner = interfaces[cls]["name"] if cls in interfaces else cls     # I<Name> for an interface
        thunks[(cls, uf)] = (f"// Original FortniteClient-Win64-Shipping.exe: RVA 0x{r:08X} (end 0x{end:08X})"
                             f"{'' if r in rfs else ', leaf (no .pdata)'}\n"
                             f"// Recovery: UHT 4.20 DECLARE_FUNCTION(exec{uf}) | Matching: see analysis/functions-uht-exec.json\n"
                             f"void {owner}::exec{uf}(UObject* Context, FFrame& Stack, void* const Z_Param__Result)\n"
                             "{\n" + "\n".join(body) + "\n}\n")
        stats["exec thunks defined"] += 1
        if exec_rva in entry_at:
            # The same body for another UFunction (linker-folded): one manifest entry per address.
            entry_at[exec_rva]["thunk_shared_by"] = entry_at[exec_rva].get("thunk_shared_by", 1) + 1
            continue
        entry_at[exec_rva] = {"start_rva": f"0x{r:08X}", "end_rva": f"0x{end:08X}", "name": f"{owner}::exec{uf}",
                              "class": cls}
        if owner != cls:
            entry_at[exec_rva]["symbol"] = f"?exec{uf}@{owner}@@SAXPEAVUObject@@AEAUFFrame@@QEAX@Z"
            stats["interface exec thunks"] += 1
        entries.append(entry_at[exec_rva])
        stats["exec thunk addresses"] += 1
        stats["exec thunk addresses, leaf"] += r not in rfs
    # Exec thunks of direct natives that are trivial accessors (tools/codegen/uht_accessors.py): the
    # native is declared (non-virtual) and defined out of line, so the thunk's call resolves through
    # the accessor's own exact match.
    acc = uht_accessors.find(dimg, base, md, nat["natives"], class_props, sup, typenames, uht_props,
                             lambda c, u, x: signature(dimg, base, syms, typenames, c, u, x, rfs))
    taken = {e["start_rva"] for e in entries}
    accessors, members = [], defaultdict(dict)
    for a in acc["natives"]:
        cls, uf = a["class"], a["ufunction"]
        # A name the class already declares (a slot) or a member name that is also a declared
        # function would not compile as the reference's source does; such accessors wait.
        specs = a["mspecs"]
        owners = {m["owner"] for m in specs}
        clash = ({a["name"]} | {m["name"] for m in specs}) & set().union(
            set(visible.get(cls, {})), *(set(visible.get(o, {})) for o in owners))
        start = f"0x{int(a['exec_rva'], 16):08X}"
        if clash or start in taken or (cls, uf) in thunks or cls in interfaces or owners & set(interfaces):
            stats["accessor thunks skipped (name or thunk already declared)"] += 1
            continue

        def fits(m: dict) -> bool:
            """The member lies in its owner's own bytes: past the superclass and inside its size."""
            o = classes.get(m["owner"], {})
            lo = classes.get(sup(m["owner"]) or "", {}).get("size") if sup(m["owner"]) else 8
            return bool(o.get("size")) and lo is not None and lo <= m["offset"] < m["offset"] + m["size"] <= o["size"]

        def conflicts(m: dict) -> bool:
            """One declaration per byte range: a plain member, or a bitfield storage unit whose bits
            several accessors may name. Anything overlapping differently waits."""
            key = ("plain", m["ctype"], m["name"], m["size"]) if m["kind"] == "plain" else ("bits", m["width"])
            lo_, hi_ = m["offset"], m["offset"] + m["size"]
            have = members[m["owner"]]
            cur = have.get(m["offset"])
            overlap = any(o < hi_ and lo_ < o + (v[3] if v[0] == "plain" else v[1]) and (o, v[:2]) != (m["offset"], key[:2])
                          for o, v in have.items())
            return (overlap or (cur is not None and cur[0] == "plain" and cur[:4] != key)
                    or (cur is not None and cur[0] == "bits"
                        and (key[0] != "bits" or cur[2].get(m.get("bit"), m["name"]) != m["name"])))

        for m in specs:
            if m.get("unreflected"):
                # Not reflected, so no record names its class: the class of the chain whose own
                # bytes hold it, as UHT would lay it out.
                c = cls
                while c and not fits(dict(m, owner=c)):
                    c = sup(c)
                if c:
                    m["owner"] = c
                    if m is specs[-1]:
                        a["owner"] = c
        if not all(fits(m) for m in specs):
            stats["accessor thunks skipped (member outside its class's own bytes)"] += 1
            continue
        if any(conflicts(m) for m in specs):
            stats["accessor thunks skipped (member conflict)"] += 1
            continue
        sig = signature(dimg, base, syms, typenames, cls, uf, int(a["exec_rva"], 16), rfs)
        accessors.append(a)
        for m in specs:
            if m["kind"] == "plain":
                members[m["owner"]][m["offset"]] = ("plain", m["ctype"], m["name"], m["size"],
                                                    m.get("alias_of") if m.get("unreflected") else None)
            else:
                members[m["owner"]].setdefault(m["offset"], ("bits", m["width"], {}))[2][m["bit"]] = m["name"]
        m = specs[-1]
        decls.setdefault(cls, []).append(f"\t{a['decl']};  // native accessor of {a['member']}")
        args = ",".join(arg for _, _, arg in sig["params"])
        call = f"P_THIS->{a['name']}({args});"
        body = [f"\t{line}" for _, line, _ in sig["params"]] + ["\tP_FINISH;", "\tP_NATIVE_BEGIN;",
                f"\t*({sig['store']}*)Z_Param__Result={call}" if sig["ret"] else f"\t{call}", "\tP_NATIVE_END;"]
        stats["exec thunks with parameters"] += bool(sig["params"])
        stats[f"accessors: {m['kind']} {a['kind']}"] += 1
        r = int(a["exec_rva"], 16)
        if f"0x{r:08X}" in recorded:
            stats["exec thunks recorded by another manifest (not generated)"] += 1
            continue
        end = function_end(dimg, rfs, r) if r in rfs else leaf_end(md, dimg, r)
        if end is None:
            continue
        thunks[(cls, uf)] = (f"// Original FortniteClient-Win64-Shipping.exe: RVA 0x{r:08X} (end 0x{end:08X})"
                             f"{'' if r in rfs else ', leaf (no .pdata)'}\n"
                             f"// Recovery: UHT 4.20 DECLARE_FUNCTION(exec{uf}); calls the native accessor "
                             f"{cls}::{a['name']} | Matching: see analysis/functions-uht-exec.json\n"
                             f"void {cls}::exec{uf}(UObject* Context, FFrame& Stack, void* const Z_Param__Result)\n"
                             "{\n" + "\n".join(body) + "\n}\n")
        entries.append({"start_rva": f"0x{r:08X}", "end_rva": f"0x{end:08X}", "name": f"{cls}::exec{uf}",
                        "class": cls})
        stats["exec thunks defined"] += 1
        stats["exec thunks of native accessors"] += 1
        stats["exec thunk addresses"] += 1
        stats["exec thunk addresses, leaf"] += r not in rfs
    for k, v in acc["rejected"].items():
        stats[f"accessor candidates rejected: {k}"] += v
    layouts = reflected_members(dimg, base, md, classes, out_order, sup, class_props, typenames, visible, decls,
                                members, stats, ctor_class)
    return {"decls": decls, "thunks": thunks, "roots_with_vptr": roots_with_vptr, "entries": entries,
            "interfaces": interfaces, "accessors": accessors, "members": {k: dict(v) for k, v in members.items()},
            "layouts": layouts,
            "enums": uht_props.enum_declarations(typenames),
            "stats": dict(stats)}
