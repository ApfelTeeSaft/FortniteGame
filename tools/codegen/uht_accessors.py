"""Native accessors: natives whose whole body reads or writes one reflected member.

Forms (the native's class or a superclass owns the member; N is its reflected offset):
- scalar getter / setter: one load from [rcx+N] and `ret`, or one store of the argument to
  [rcx+N] and `ret`: `return Member;` / `Member = Value;`;
- struct getter by value: a copy of the struct at [rcx+N] to the hidden return pointer rdx, then
  `mov rax, rdx`: `return Member;`;
- struct getter through an out parameter: the same copy to the reference in rdx, no return
  value: `Out = Member;`;
- struct setter: a copy of the struct referenced by rdx to [rcx+N]: `Member = Value;`;
- bitfield getter / setter: the storage unit at [rcx+N] masked (and shifted) to one bit, or
  that bit replaced by the argument's low bit.

Each is accepted only when all of these agree:
- the member is a reflected property at that offset (or, for a bitfield, at that bit). A bool
  is located through its SetBit function: `mov byte ptr [rcx+N], 1` for a native bool,
  `or byte|dword ptr [rcx+N], mask` for a bitfield;
- the property's C++ type is the UFunction's return type, its only parameter type, or (a
  struct copied out) its only out parameter's type;
- the copy covers exactly the struct's reflected size (FStructParams), or the instruction
  width fits the scalar type, or the bitfield's storage width (its SetBit operand) is the access width.

Such natives are defined out of line, one translation unit per package
(Source/Generated/Natives/<Package>.natives.cpp). The reference compiles them in the class's own
.cpp, apart from the exec thunks, which therefore call them. Their members are declared at their
offsets in Classes.gen.h. A thunk's call then resolves through the accessor's exact match.

A scalar getter or setter whose offset no reflected property of the class chain covers is
accepted too, when every property's extent and every bool's location is known (so the bytes are
known to be free) and the UFunction's type fits the access width. Its member is declared with
the UFunction's type and a name inferred from the UFunction's in UE's conventions (GetX and
SetX name X, a bool takes the b prefix; a getter's name wins over a setter's). That is a
descriptive alias, not the original name, and the declaration says so. A setter without the
Set prefix names it after its parameter. An accessor whose member no such name fits, or whose
name a declared name already takes, is left out. The owner is the class of the chain whose own bytes hold it
(tools/codegen/uht_exec.py).

Only types with a plain MSVC decoration are accepted: bool, the sized integers, float, double,
pointers to reflected classes, enums, and structs the shims define with `struct`.
TEnumAsByte signatures are left out.
"""
from __future__ import annotations

import re
import struct
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHIMS = ROOT / "FortniteGameCode" / "Shims" / "FortniteGameCode"

LOAD = [  # scalar getter: (instruction pattern, register class)
    (r"movzx eax, byte ptr \[rcx \+ (0x[0-9a-f]+)\]", "b1"),
    (r"mov eax, dword ptr \[rcx \+ (0x[0-9a-f]+)\]", "i4"),
    (r"mov rax, qword ptr \[rcx \+ (0x[0-9a-f]+)\]", "i8"),
    (r"movss xmm0, dword ptr \[rcx \+ (0x[0-9a-f]+)\]", "f4"),
    (r"movsd xmm0, qword ptr \[rcx \+ (0x[0-9a-f]+)\]", "f8"),
]
STORE = [  # scalar setter
    (r"mov byte ptr \[rcx \+ (0x[0-9a-f]+)\], dl", "b1"),
    (r"mov word ptr \[rcx \+ (0x[0-9a-f]+)\], dx", "i2"),
    (r"mov dword ptr \[rcx \+ (0x[0-9a-f]+)\], edx", "i4"),
    (r"mov qword ptr \[rcx \+ (0x[0-9a-f]+)\], rdx", "i8"),
    (r"movss dword ptr \[rcx \+ (0x[0-9a-f]+)\], xmm1", "f4"),
    (r"movsd qword ptr \[rcx \+ (0x[0-9a-f]+)\], xmm1", "f8"),
]
SCALAR = {"bool": ("_N", "b1"), "int8": ("C", "b1"), "uint8": ("E", "b1"), "int16": ("F", "i2"),
          "uint16": ("G", "i2"), "int32": ("H", "i4"), "uint32": ("I", "i4"), "int64": ("_J", "i8"),
          "uint64": ("_K", "i8"), "float": ("M", "f4"), "double": ("N", "f8")}
SIZE = {"b1": (1, 1), "i2": (2, 2), "i4": (4, 4), "i8": (8, 8), "f4": (4, 4), "f8": (8, 8)}
WIDTH = {"byte": 1, "word": 2, "dword": 4, "qword": 8, "xmmword": 16}
COPY_OPS = ("mov", "movzx", "movss", "movsd", "movups", "movaps", "movdqu", "movdqa", "movq", "movd")
MEM = r"(byte|word|dword|qword|xmmword) ptr \[(rcx|rdx)(?: \+ (0x[0-9a-f]+|\d+))?\]"


FAMILY = {}
for _b in ("ax", "bx", "cx", "dx"):
    for _r in (_b[0] + "l", _b[0] + "h", _b, "e" + _b, "r" + _b):
        FAMILY[_r] = "r" + _b
for _b in ("si", "di", "bp", "sp"):
    for _r in (_b + "l", _b, "e" + _b, "r" + _b):
        FAMILY[_r] = "r" + _b
for _n in range(8, 16):
    for _s in ("", "d", "w", "b"):
        FAMILY[f"r{_n}{_s}"] = f"r{_n}"
NUM = r"(-?0x[0-9a-f]+|-?\d+)"


def family(reg: str) -> str:
    """Register family: al/ax/eax/rax -> rax, r8b/r8d -> r8; xmm registers as they are."""
    return FAMILY.get(reg, reg)


_KEYWORDS: dict[str, str] | None = None


def record_keyword(name: str) -> str | None:
    """'U' for a type the shims define with `struct`, 'V' with `class`, None if not defined.
    The structs Classes.gen.h defines (GENERATED_STRUCTS, set by uht_exec.build) are `struct`."""
    global _KEYWORDS
    if _KEYWORDS is None:
        _KEYWORDS = {}
        for h in SHIMS.glob("*.h"):
            for kw, n in re.findall(r"^(?:__declspec\(align\(\d+\)\)\s+)?(struct|class)\s+(?:alignas\(\d+\)\s+)?(F\w+)\b[^;]*$",
                                    h.read_text(encoding="utf-8"), re.M):
                _KEYWORDS.setdefault(n, "U" if kw == "struct" else "V")
    return _KEYWORDS.get(name) or ("U" if name in GENERATED_STRUCTS else None)


GENERATED_STRUCTS: set[str] = set()


def width_class(ctype: str, enums: dict[str, int]) -> str | None:
    """The register class a type is loaded or stored with, or None if not supported."""
    if ctype in SCALAR:
        return SCALAR[ctype][1]
    if re.fullmatch(r"[AUI][A-Za-z0-9_]+\*", ctype):
        return "i8"
    if ctype in enums:
        return {1: "b1", 2: "i2", 4: "i4", 8: "i8"}.get(enums[ctype])
    return None


TEMPLATES = ("TEnumAsByte", "TSubclassOf")    # class templates (V) the shims define


def mangle(cls: str, name: str, ret: str | None, params: list[str], const: bool, enums: dict[str, int]) -> str:
    """MSVC (x64) decorated name of a public non-virtual member function with the types above.
    A template-id (`?$Name@args@`) encodes its arguments with a fresh back-reference table and
    counts as one name in the enclosing one (probed with v140)."""

    def qual(parts: list[str], table: list[str]) -> str:   # innermost first: names or back-references
        out = ""
        for p in parts:
            if p in table:
                out += str(table.index(p))
            else:
                out += (p if p.startswith("?$") else p + "@")
                if len(table) < 10:
                    table.append(p)
        return out + "@"

    def typ(t: str, table: list[str]) -> str:
        if t in SCALAR:
            return SCALAR[t][0]
        m = re.fullmatch(r"(\w+)<(.+)>", t)
        if m and m.group(1) in TEMPLATES:
            tid = "?$" + m.group(1) + "@" + typ(m.group(2), []) + "@"
            return "V" + qual([tid], table)
        m = re.fullmatch(r"(const )?(F\w+)&", t)
        if m and record_keyword(m.group(2)):
            return ("AEB" if m.group(1) else "AEA") + record_keyword(m.group(2)) + qual([m.group(2)], table)
        if re.fullmatch(r"F\w+", t) and record_keyword(t):
            return record_keyword(t) + qual([t], table)
        if t.endswith("*"):
            return "PEAV" + qual([t[:-1]], table)
        if re.fullmatch(r"[AUI]\w+", t):                 # a class used as a template argument
            return "V" + qual([t], table)
        if t in enums or re.fullmatch(r"E\w+(::Type)?", t):
            return "W4" + qual(list(reversed(t.split("::"))), table)
        raise ValueError(t)

    names: list[str] = []
    head = "?" + qual([name, cls], names)
    # A returned enum, struct or class template (a user-defined type, not a pointer) carries the
    # ?A storage prefix.
    udt = ret is not None and (ret in enums or (re.fullmatch(r"F\w+", ret) and record_keyword(ret))
                               or re.fullmatch(r"(%s)<.+>" % "|".join(TEMPLATES), ret))
    rcode = ("?A" if udt else "") + typ(ret, names) if ret else "X"
    return (head + "QE" + ("B" if const else "A") + "A" + rcode
            + ("".join(typ(p, names) for p in params) + "@" if params else "X") + "Z")


def bool_offset(dimg, base: int, p: dict) -> int | None:
    """Offset of a native (non-bitfield) bool from its SetBit function: mov byte ptr [rcx+N], 1."""
    if not p["func2"]:
        return None
    try:
        b = dimg.read(p["func2"] - base, 8)
    except ValueError:
        return None
    if b[:4] == b"\xc6\x01\x01\xc3":     # a struct's first member: mov byte ptr [rcx], 1 (no displacement)
        return 0
    if b[:2] == b"\xc6\x41" and b[3] == 1 and b[4] == 0xC3:
        return b[2]
    if b[:2] == b"\xc6\x81" and b[6] == 1 and b[7] == 0xC3:
        return struct.unpack_from("<I", b, 2)[0]
    return None


def bitfield_bit(dimg, base: int, md, p: dict) -> tuple[int, int] | None:
    """(absolute bit index, storage width) of a bitfield bool, from its SetBit function:
    `or byte|dword ptr [rcx+N], mask; ret` with a single-bit mask. The operand width is the
    storage unit's (uint8 or uint32); FBoolPropertyParams.ElementSize is 1 for both."""
    if not p["func2"]:
        return None
    try:
        b = dimg.read(p["func2"] - base, 16)
    except ValueError:
        return None
    ins = []
    for i in md.disasm(b, p["func2"]):
        ins.append(i)
        if len(ins) == 2:
            break
    if len(ins) != 2 or ins[1].mnemonic != "ret":
        return None
    m = re.fullmatch(r"(byte|word|dword) ptr \[rcx(?: \+ (0x[0-9a-f]+|\d+))?\], (0x[0-9a-f]+|\d+)", ins[0].op_str)
    if ins[0].mnemonic != "or" or not m:
        return None
    mask = int(m.group(3), 0)
    if mask & (mask - 1):
        return None
    return int(m.group(2) or "0", 0) * 8 + mask.bit_length() - 1, WIDTH[m.group(1)]


# Bytes a reflected property occupies (ElementSize), by property class, in UE4.20 Win64. Structs
# take FStructParams.SizeOf; enums their underlying property's size.
PROP_BYTES = {"Byte": 1, "Int8": 1, "Int16": 2, "UInt16": 2, "Int": 4, "UInt32": 4, "Float": 4,
              "Int64": 8, "UInt64": 8, "Double": 8, "Name": 8, "Object": 8, "Class": 8, "WeakObject": 8,
              "LazyObject": 0x1C, "SoftObject": 0x28, "SoftClass": 0x28, "Interface": 0x10, "Str": 0x10,
              "Array": 0x10, "Text": 0x18, "Map": 0x50, "Set": 0x50, "Delegate": 0x10,
              "MulticastDelegate": 0x10}


def member_alias(ufunction: str, kind: str, ctype: str, param: str | None = None) -> str | None:
    """A descriptive name for an unreflected member, from its accessor's UFunction name in UE's
    conventions: GetX / SetX -> X, and a bool takes the b prefix (IsLoading -> bIsLoading,
    AreBuildingsLoaded -> bAreBuildingsLoaded). A setter without the Set prefix names it after its
    parameter (Init(MainWidget) -> MainWidget). An alias, not the original name. None when no
    such name differs from the function's own."""
    if kind == "set" and not ufunction.startswith("Set") and param:
        n = param if ctype != "bool" or re.match(r"b[A-Z]", param) else "b" + param[0].upper() + param[1:]
        return n if n != ufunction and re.fullmatch(r"[A-Za-z_]\w*", n) else None
    n = ufunction
    for p in ("Get",) if kind == "get" else ("Set",):
        if n.startswith(p) and len(n) > len(p) and (n[len(p)].isupper() or n[len(p)] == "b"):
            n = n[len(p):]
    if ctype == "bool" and not re.match(r"b[A-Z]", n):
        n = "b" + n[0].upper() + n[1:]
    return n if n != ufunction and re.fullmatch(r"[A-Za-z_]\w*", n) else None


def rename_member(a: dict, m: dict, name: str) -> None:
    """Give an accessor's unreflected member another name, in its body too."""
    m["name"] = name
    a["member"] = name
    if a["kind"] == "set":
        param = a["body"].split(" = ", 1)[1].rstrip(";")
        # A member named after the parameter is reached through this, as UE source writes it.
        a["body"] = f"\t{'this->' if param == name else ''}{name} = {param};"
    else:
        a["body"] = f"\treturn {name};"


def unreflected_bytes(dimg, base: int, md, chain_props, names, lo: int, hi: int) -> str | None:
    """Why [lo, hi) may hold a reflected property of the class chain, or None when it cannot.

    chain_props: the reflected properties of the class and every superclass. Each occupies
    [offset, offset + ElementSize * ArrayDim); a bool, the byte (or storage unit) its SetBit
    function writes. A property whose extent is not known, or a bool whose location is not,
    could cover the range: the range is then not known to be free."""
    for p in chain_props:
        t = p["type"]
        if t == "Bool":
            off = bool_offset(dimg, base, p)
            if off is not None:
                start, size = off, 1
            else:
                bit = bitfield_bit(dimg, base, md, p)
                if bit is None:
                    return "a bool of the class chain not located"
                start, size = (bit[0] // 8) // bit[1] * bit[1], bit[1]
        else:
            start = p["offset"]
            if t == "Struct":
                info = names.structs.get(p["func"] - base) if p["func"] else None
                size = info[1] if info else None
            elif t == "Enum":
                size = PROP_BYTES.get(p["inner"][0]["type"]) if p.get("inner") else None
            else:
                size = PROP_BYTES.get(t)
            if size is None:
                if start < hi:
                    return f"extent of {p['name']} ({t}) not known"
                continue
            size *= max(p["dim"], 1)
        if start < hi and lo < start + size:
            return f"overlaps reflected {p['name']}"
    return None


def copy_shape(ins) -> dict | None:
    """A body (without its ret) that only copies bytes between [rcx+...] and [rdx+...]: the
    source and destination bases, the constant src - dst offset, the copied size and whether
    rdx is returned. None unless the destination is covered exactly once from offset 0."""
    regs, stores, ret_rdx = {}, [], False
    for i in ins:
        mn, ops = i.mnemonic, i.op_str
        if mn == "mov" and ops == "rax, rdx":
            ret_rdx = True
            continue
        m = re.fullmatch(r"(\w+), " + MEM, ops)
        if mn in COPY_OPS and m:
            reg, w, b, off = m.groups()
            regs[family(reg)] = (b, int(off or "0", 0), WIDTH[w])
            continue
        m = re.fullmatch(MEM + r", (\w+)", ops)
        if mn in COPY_OPS and m:
            w, b, off, reg = m.groups()
            src = regs.get(family(reg))
            if src is None or src[2] != WIDTH[w] or src[0] == b:
                return None
            stores.append((b, int(off or "0", 0), WIDTH[w], src[0], src[1]))
            continue
        return None
    if not stores:
        return None
    dst = {s[0] for s in stores}
    srcb = {s[3] for s in stores}
    delta = {s[4] - s[1] for s in stores}
    if len(dst) != 1 or len(srcb) != 1 or len(delta) != 1:
        return None
    cover = sorted((s[1], s[1] + s[2]) for s in stores)
    at = 0
    for lo, hi in cover:
        if lo != at:
            return None
        at = hi
    return {"dst": dst.pop(), "src": srcb.pop(), "delta": delta.pop(), "size": at, "ret_rdx": ret_rdx}


def bit_shape(ins) -> dict | None:
    """Bitfield getter (load the unit at [rcx+N], optional shift, `and 1`) or setter (clear the
    bit, take the argument's low bit, optional shift, `or` it in). Returns kind, N, width, bit."""
    t = [(i.mnemonic, i.op_str) for i in ins]
    m = re.fullmatch(r"(eax|al), (byte|dword) ptr \[rcx(?: \+ (0x[0-9a-f]+|\d+))?\]", t[0][1]) if t else None
    if m and t[0][0] in ("mov", "movzx"):
        width = WIDTH[m.group(2)]
        off = int(m.group(3) or "0", 0)
        rest, bit = t[1:], 0
        if rest and rest[0][0] == "shr" and re.fullmatch(r"(eax|al), " + NUM, rest[0][1]):
            bit, rest = int(rest[0][1].split(", ")[1], 0), rest[1:]
        if [x for x in rest] in ([("and", "eax, 1")], [("and", "al, 1")]) and bit < 8 * width:
            # For a uint32 unit, `return b;` masks eax and `return b ? true : false;` masks al
            # (v140, probed); a uint8 unit masks al either way.
            ternary = width == 4 and rest[0][1].startswith("al")
            return {"kind": "get", "offset": off, "width": width, "bit": bit, "ternary": ternary}
        return None
    m = re.fullmatch(r"(byte|dword) ptr \[rcx(?: \+ (0x[0-9a-f]+|\d+))?\], " + NUM, t[0][1]) if t else None
    if m and t[0][0] == "and" and t[-1][0] == "or":
        width = WIDTH[m.group(1)]
        off = int(m.group(2) or "0", 0)
        clear = int(m.group(3), 0)
        last = re.fullmatch(r"(byte|dword) ptr \[rcx(?: \+ (0x[0-9a-f]+|\d+))?\], (\w+)", t[-1][1])
        if not last or WIDTH[last.group(1)] != width or int(last.group(2) or "0", 0) != off:
            return None
        bit = 0
        for mn, ops in t[1:-1]:
            if mn == "shl" and re.fullmatch(r"\w+, " + NUM, ops):
                bit = int(ops.split(", ")[1], 0)
            elif not ((mn == "movzx" and ops.endswith(", dl")) or (mn == "and" and ops.endswith(", 1"))
                      or (mn == "mov" and ops.endswith(", edx"))):
                return None
        full = (1 << (8 * width)) - 1
        if clear & full != full ^ (1 << bit):
            return None
        return {"kind": "set", "offset": off, "width": width, "bit": bit}
    return None


CC = {"g": (">", "s"), "ge": (">=", "s"), "l": ("<", "s"), "le": ("<=", "s"), "a": (">", "u"),
      "ae": (">=", "u"), "b": ("<", "u"), "be": ("<=", "u"), "e": ("==", ""), "ne": ("!=", "")}
SIGNED = {"int8", "int16", "int32", "int64"}
INTS = SIGNED | {"uint8", "uint16", "uint32", "uint64"}
GLOAD = [  # the pointee's member, loaded through rax into the return register
    (r"movzx eax, byte ptr \[rax \+ (0x[0-9a-f]+|\d+)\]", "b1"),
    (r"mov eax, dword ptr \[rax \+ (0x[0-9a-f]+|\d+)\]", "i4"),
    (r"mov rax, qword ptr \[rax \+ (0x[0-9a-f]+|\d+)\]", "i8"),
    (r"movss xmm0, dword ptr \[rax \+ (0x[0-9a-f]+|\d+)\]", "f4"),
]


def cmp_shape(ins) -> dict | None:
    """`cmp <width> ptr [rcx+N], imm; set<cc> al` (before the ret): `return Member <op> imm;`."""
    if len(ins) != 2 or ins[0].mnemonic != "cmp" or ins[1].op_str != "al" or not ins[1].mnemonic.startswith("set"):
        return None
    m = re.fullmatch(r"(byte|word|dword|qword) ptr \[rcx(?: \+ (0x[0-9a-f]+|\d+))?\], " + NUM, ins[0].op_str)
    if not m:
        return None
    return {"offset": int(m.group(2) or "0", 0), "width": WIDTH[m.group(1)], "imm": int(m.group(3), 0),
            "cc": ins[1].mnemonic[3:]}


def guard_shape(ins, ret, dimg, md) -> dict | None:
    """`mov rax, [rcx+N]; test rax, rax; je null; <load [rax+M]>; ret` with the null path straight
    after: one zeroing instruction and ret. `return Ptr ? Ptr->Member : 0;` (probed with v140)."""
    if len(ins) != 4 or ins[0].mnemonic != "mov" or (ins[1].mnemonic, ins[1].op_str) != ("test", "rax, rax") \
            or ins[2].mnemonic != "je":
        return None
    m0 = re.fullmatch(r"rax, qword ptr \[rcx \+ (0x[0-9a-f]+|\d+)\]", ins[0].op_str)
    if not m0 or not re.fullmatch(r"0x[0-9a-f]+", ins[2].op_str) or int(ins[2].op_str, 16) != ret.address + 1:
        return None
    load = f"{ins[3].mnemonic} {ins[3].op_str}"
    hit = next(((int(m.group(1), 0), wc) for pat, wc in GLOAD for m in [re.fullmatch(pat, load)] if m), None)
    if hit is None:
        return None
    try:
        tail = list(md.disasm(dimg.read(ret.address + 1, 16), ret.address + 1))[:2]
    except ValueError:
        return None
    if tail and tail[0].mnemonic == "ret" and not tail[0].op_str:
        # The null path returns rax as it is: zero after `test rax, rax; je` (int, bool, pointer).
        return {"ptr": int(m0.group(1), 0), "offset": hit[0], "wc": hit[1], "zero": "rax", "end": tail[0].address + 1}
    if len(tail) != 2 or tail[1].mnemonic != "ret" or tail[1].op_str:
        return None
    return {"ptr": int(m0.group(1), 0), "offset": hit[0], "wc": hit[1],
            "zero": f"{tail[0].mnemonic} {tail[0].op_str}", "end": tail[1].address + 1}


def find(dimg, base: int, md, natives: list[dict], class_props, sup, names, uht_props, signature) -> dict:
    """Accessors among `natives` (native-implementations.json entries).

    class_props(cls) -> decoded reflected properties of cls; sup(cls) -> superclass or None;
    signature(cls, ufunction, exec_rva) -> uht_exec.signature result. Each accessor carries its
    declaration, definition head and body, MSVC symbol and member: {"kind": "plain", "offset",
    "ctype", "name", "size"} or {"kind": "bit", "offset", "width", "bit", "name"}.
    """
    rejected = defaultdict(int)
    examples = defaultdict(list)     # reason -> [(native, body)], for the survey only
    enum_sizes: dict[str, int] = {}
    out = []
    execs = defaultdict(int)
    for n in natives:
        execs[n["exec_rva"]] += 1

    def member_at(cls: str, off: int):
        c = cls
        while c:
            for p in class_props(c):
                if p["type"] == "Bool":
                    if bool_offset(dimg, base, p) == off:
                        return c, p, "bool"
                    continue
                if p["offset"] != off or p["dim"] != 1:
                    continue
                if p["type"] == "Byte" and p["func"]:
                    e = names.enum(p["func"], base, "uint8")
                    if e is None:
                        return None
                    enum_sizes[e["cpp"]] = 1
                    return c, p, (e["cpp"] if e["form"] == uht_props.ENUM_CLASS else f"TEnumAsByte<{e['cpp']}>")
                q = uht_props.parameter(dict(p, flags=0), names, base)
                if q is None:
                    return None
                ctype = q["decl"].rsplit(" ", 1)[0]
                if p["type"] == "Enum":
                    enum_sizes[ctype] = {"Byte": 1, "UInt16": 2, "Int16": 2, "Int": 4, "UInt32": 4,
                                         "Int64": 8, "UInt64": 8}.get(p["inner"][0]["type"] if p["inner"] else "", 0)
                return c, p, ctype
            c = sup(c)
        return None

    def bit_at(cls: str, absbit: int, width: int):
        c = cls
        while c:
            for p in class_props(c):
                if p["type"] == "Bool" and bitfield_bit(dimg, base, md, p) == (absbit, width):
                    return c, p
            c = sup(c)
        return None

    for n in natives:
        if n.get("confidence") != "high-confidence inferred" or n.get("call") not in ("call", "jmp"):
            rejected["not a high-confidence direct native"] += 1
            continue
        if execs[n["exec_rva"]] != 1:
            rejected["thunk shared"] += 1
            continue
        r = int(n["rva"], 16)
        try:
            code = dimg.read(r, 64)
        except ValueError:
            continue
        ins = []
        for i in md.disasm(code, r):
            ins.append(i)
            if i.mnemonic in ("ret", "jmp", "call") or len(ins) > 10:
                break
        if not ins or ins[-1].mnemonic != "ret" or ins[-1].op_str:
            rejected["not a short body ending in ret"] += 1
            continue
        cls, uf = n["class"], n["ufunction"]
        name = n["name"].split("::", 1)[1]
        const_of = lambda s: " const" if s["const"] else ""   # noqa: E731
        rec = None
        if len(ins) == 2:
            text = f"{ins[0].mnemonic} {ins[0].op_str}"
            kind = off = wc = None
            for pat, w in LOAD:
                m = re.fullmatch(pat, text)
                if m:
                    kind, off, wc = "get", int(m.group(1), 16), w
            for pat, w in STORE:
                m = re.fullmatch(pat, text)
                if m:
                    kind, off, wc = "set", int(m.group(1), 16), w
            if kind is None:
                rejected["other shape"] += 1
                examples["other shape"].append((n["name"], "; ".join(f"{i.mnemonic} {i.op_str}" for i in ins)))
                continue
            hit = member_at(cls, off)
            sig = signature(cls, uf, int(n["exec_rva"], 16)) if hit is None else None
            if hit is None:
                # A member no reflected property covers: named by member_alias from the UFunction
                # and typed by it (its return or only parameter type, at the access width).
                why = "signature not recovered"
                if sig is not None:
                    ptypes = [d.rsplit(" ", 1)[0] for d, _, _ in sig["params"]]
                    vtype = (sig["ret"] if kind == "get" and not ptypes
                             else ptypes[0] if kind == "set" and sig["ret"] is None and len(ptypes) == 1 else None)
                    why = None
                    if vtype is None or vtype.startswith("TEnumAsByte<") or width_class(vtype, enum_sizes) != wc:
                        why = "signature disagrees with the access"
                    else:
                        chain, c = [], cls
                        while c:
                            chain += class_props(c)
                            c = sup(c)
                        why = unreflected_bytes(dimg, base, md, chain, names, off, off + SIZE[wc][0])
                if why is not None:
                    rejected["no reflected member at the offset"] += 1
                    rejected[f"unreflected member refused: {why.split(' ')[0] if why.startswith('overlaps') else why}"] += 1
                    examples["no reflected member at the offset"].append((n["name"], "; ".join(f"{i.mnemonic} {i.op_str}" for i in ins)))
                    continue
                alias = member_alias(uf, kind, vtype,
                                     sig["params"][0][0].rsplit(" ", 1)[1] if kind == "set" else None)
                if alias is None:
                    rejected["no reflected member at the offset"] += 1
                    rejected["unreflected member refused: no name inferable from the UFunction"] += 1
                    continue
                hit = (cls, {"name": alias, "unreflected": True}, vtype)
            owner, prop, mtype = hit
            if sig is None:
                sig = signature(cls, uf, int(n["exec_rva"], 16))
            if sig is None:
                rejected["signature not recovered"] += 1
                continue
            ptypes = [d.rsplit(" ", 1)[0] for d, _, _ in sig["params"]]
            bare = mtype.replace("TEnumAsByte<", "")[:-1]
            if kind == "get":
                ok = not ptypes and sig["ret"] is not None and sig["ret"] in (mtype, bare)
                vtype = sig["ret"]
            else:
                ok = sig["ret"] is None and len(ptypes) == 1 and ptypes[0] in (mtype, bare)
                vtype = ptypes[0] if ptypes else None
            if not ok:
                rejected["signature disagrees with the member"] += 1
                continue
            if width_class(vtype, enum_sizes) != wc or (mtype.startswith("TEnumAsByte<") and wc != "b1"):
                rejected["width disagrees"] += 1
                continue
            size, align = SIZE[width_class(mtype if not mtype.startswith("TEnumAsByte<") else "uint8", enum_sizes) or wc]
            member = {"kind": "plain", "offset": off, "ctype": mtype, "name": prop["name"], "size": size, "align": align}
            if prop.get("unreflected"):
                member["unreflected"] = True
                member["alias_of"] = uf
            if kind == "get":
                decl, body = f"{sig['ret']} {name}(){const_of(sig)}", f"\treturn {prop['name']};"
            else:
                pdecl = sig["params"][0][0]
                decl, body = f"void {name}({pdecl}){const_of(sig)}", f"\t{prop['name']} = {pdecl.rsplit(' ', 1)[1]};"
            if any("TEnumAsByte" in t for t in ptypes + [sig["ret"] or ""]):
                # A TEnumAsByte has a user copy constructor: it is returned through a hidden
                # pointer and passed by reference, so a one-instruction body cannot have one.
                rejected["TEnumAsByte signature"] += 1
                continue
            member["owner"] = owner
            rec = ([member], sig, ptypes, decl, body, kind, ins[-1].address + 1)
        else:
            body_ins = ins[:-1]
            cmpd = cmp_shape(body_ins)
            guard = None if cmpd else guard_shape(body_ins, ins[-1], dimg, md)
            shape = None if (cmpd or guard) else copy_shape(body_ins)
            bits = None if (cmpd or guard or shape) else bit_shape(body_ins)
            if shape is None and bits is None and cmpd is None and guard is None:
                rejected["other shape"] += 1
                examples["other shape"].append((n["name"], "; ".join(f"{i.mnemonic} {i.op_str}" for i in ins)))
                continue
            sig = signature(cls, uf, int(n["exec_rva"], 16))
            if sig is None:
                rejected["signature not recovered"] += 1
                continue
            ptypes = [d.rsplit(" ", 1)[0] for d, _, _ in sig["params"]]
            end = ins[-1].address + 1
            if cmpd is not None:
                kind, off = "get", cmpd["offset"]
                hit = member_at(cls, off) if off > 0 else None
                if hit is None:
                    rejected["no reflected member at the offset"] += 1
                    continue
                owner, prop, mtype = hit
                op, sign = CC.get(cmpd["cc"], (None, None))
                wc = width_class(mtype, enum_sizes)
                is_ptr = mtype.endswith("*")
                if (op is None or wc is None or SIZE[wc][0] != cmpd["width"] or mtype not in INTS and not is_ptr
                        or (sign == "s" and mtype not in SIGNED) or (sign == "u" and mtype in SIGNED)
                        or (is_ptr and (cmpd["imm"] != 0 or op not in ("==", "!="))) or sig["ret"] != "bool" or ptypes):
                    rejected["comparison disagrees with the member"] += 1
                    continue
                imm = cmpd["imm"]
                if mtype in SIGNED and imm >= 1 << (8 * cmpd["width"] - 1):
                    imm -= 1 << (8 * cmpd["width"])
                lit = "nullptr" if is_ptr else str(imm)
                decl, body = f"bool {name}(){const_of(sig)}", f"\treturn {prop['name']} {op} {lit};"
                members = [{"kind": "plain", "offset": off, "ctype": mtype, "name": prop["name"],
                            "size": SIZE[wc][0], "align": SIZE[wc][1], "owner": owner}]
            elif guard is not None:
                kind, end = "get", guard["end"]
                hp = member_at(cls, guard["ptr"])
                if hp is None or not re.fullmatch(r"[AU]\w+\*", hp[2]):
                    rejected["no reflected pointer member at the offset"] += 1
                    continue
                target = hp[2][:-1]
                hm = member_at(target, guard["offset"])
                if hm is None:
                    rejected["no reflected member of the pointee at the offset"] += 1
                    continue
                powner, pprop, ptype = hp
                mowner, mprop, mtype = hm
                wc = width_class(mtype, enum_sizes)
                zero = {"bool": "xor al, al", "float": "xorps xmm0, xmm0"}.get(mtype, "xor eax, eax")
                default = {"bool": "false", "float": "0.f"}.get(mtype, "nullptr" if mtype.endswith("*") else "0")
                if (wc != guard["wc"] or guard["zero"] not in (zero, "rax" if mtype != "float" else zero)
                        or sig["ret"] != mtype or ptypes
                        or not (mtype in SCALAR or mtype.endswith("*"))):
                    rejected["guarded getter disagrees with the members"] += 1
                    continue
                decl = f"{mtype} {name}(){const_of(sig)}"
                body = f"\treturn {pprop['name']} ? {pprop['name']}->{mprop['name']} : {default};"
                members = [{"kind": "plain", "offset": guard["ptr"], "ctype": ptype, "name": pprop["name"],
                            "size": 8, "align": 8, "owner": powner},
                           {"kind": "plain", "offset": guard["offset"], "ctype": mtype, "name": mprop["name"],
                            "size": SIZE[wc][0], "align": SIZE[wc][1], "owner": mowner}]
            elif shape is not None:
                if shape["src"] == "rcx" and shape["dst"] == "rdx":
                    kind = "get" if shape["ret_rdx"] else "out"
                    off = shape["delta"]
                elif shape["src"] == "rdx" and shape["dst"] == "rcx" and not shape["ret_rdx"]:
                    kind, off = "set", -shape["delta"]
                else:
                    rejected["other copy"] += 1
                    continue
                hit = member_at(cls, off) if off > 0 else None
                # A struct, or a TEnumAsByte / TSubclassOf member: class types with user
                # constructors, returned through the hidden pointer like a struct.
                wrapped = hit is not None and (
                    (hit[2].startswith("TEnumAsByte<") and shape["size"] == 1)
                    or (hit[2].startswith("TSubclassOf<") and shape["size"] == 8))
                if hit is None or (hit[1]["type"] != "Struct" and not wrapped):
                    rejected["no reflected struct member at the offset"] += 1
                    examples["no reflected struct member at the offset"].append((n["name"], "; ".join(f"{i.mnemonic} {i.op_str}" for i in ins)))
                    continue
                owner, prop, mtype = hit
                info = ((mtype, shape["size"], shape["size"]) if wrapped
                        else names.structs.get(prop["func"] - base) if prop["func"] else None)
                if not info or info[1] != shape["size"] or not (wrapped or record_keyword(mtype)):
                    rejected["struct size or model disagrees"] += 1
                    continue
                if kind == "get":
                    ok = not ptypes and sig["ret"] == mtype
                    decl, body = f"{mtype} {name}(){const_of(sig)}", f"\treturn {prop['name']};"
                elif kind == "out":
                    ok = sig["ret"] is None and ptypes == [f"{mtype}&"]
                    pdecl = sig["params"][0][0] if ok else ""
                    decl, body = f"void {name}({pdecl}){const_of(sig)}", f"\t{pdecl.rsplit(' ', 1)[-1]} = {prop['name']};"
                else:
                    ok = sig["ret"] is None and len(ptypes) == 1 and ptypes[0] in (f"const {mtype}&", mtype)
                    pdecl = sig["params"][0][0] if ok else ""
                    decl, body = f"void {name}({pdecl}){const_of(sig)}", f"\t{prop['name']} = {pdecl.rsplit(' ', 1)[-1]};"
                if not ok:
                    rejected["signature disagrees with the member"] += 1
                    continue
                members = [{"kind": "plain", "offset": off, "ctype": mtype, "name": prop["name"], "size": info[1],
                            "align": info[2], "owner": owner}]
            else:
                kind, off, width = bits["kind"], bits["offset"], bits["width"]
                if off % width:
                    rejected["misaligned"] += 1
                    continue
                hit = bit_at(cls, off * 8 + bits["bit"], width)
                if hit is None:
                    rejected["no reflected bitfield at the bit"] += 1
                    examples["no reflected bitfield at the bit"].append((n["name"], "; ".join(f"{i.mnemonic} {i.op_str}" for i in ins)))
                    continue
                owner, prop = hit
                if kind == "get":
                    ok = not ptypes and sig["ret"] == "bool"
                    value = f"{prop['name']} ? true : false" if bits.get("ternary") else prop["name"]
                    decl, body = f"bool {name}(){const_of(sig)}", f"\treturn {value};"
                else:
                    ok = sig["ret"] is None and ptypes == ["bool"]
                    pdecl = sig["params"][0][0] if ok else ""
                    decl, body = f"void {name}({pdecl}){const_of(sig)}", f"\t{prop['name']} = {pdecl.rsplit(' ', 1)[-1]};"
                if not ok:
                    rejected["signature disagrees with the member"] += 1
                    continue
                members = [{"kind": "bit", "offset": off, "width": width, "bit": bits["bit"], "name": prop["name"],
                            "size": width, "align": width, "owner": owner}]
            rec = (members, sig, ptypes, decl, body, kind, end)
        members, sig, ptypes, decl, body, kind, end = rec
        try:
            symbol = mangle(cls, name, sig["ret"], ptypes, sig["const"], enum_sizes)
        except ValueError:
            rejected["type not mangled"] += 1
            continue
        if any(m["offset"] % m["align"] for m in members):
            rejected["misaligned"] += 1
            continue
        first = members[-1]       # the member the accessor reads or writes (after its pointer, if any)
        out.append({"class": cls, "ufunction": uf, "name": name, "rva": r, "end": end,
                    "exec_rva": n["exec_rva"], "kind": kind, "member": first["name"], "owner": first["owner"],
                    "offset": first["offset"], "size": first["size"], "mspecs": members,
                    "decl": decl, "head": decl.replace(f"{name}(", f"{cls}::{name}(", 1), "body": body,
                    "symbol": symbol, "pdata": bool(n.get("pdata")),
                    "unreflected": bool(first.get("unreflected"))})
    # A getter and a setter of the same unreflected bytes must agree on the member's name: the
    # getter's alias names it (a getter says what the member holds), else the first setter's.
    chosen: dict[tuple[str, int], tuple[str, str]] = {}
    for a in sorted(out, key=lambda a: (a["kind"] != "get", a["name"])):
        for m in a["mspecs"]:
            if m.get("unreflected"):
                chosen.setdefault((a["class"], m["offset"]), (m["name"], m["alias_of"]))
    for a in out:
        for m in a["mspecs"]:
            if m.get("unreflected"):
                name, m["alias_of"] = chosen[(a["class"], m["offset"])]
                rename_member(a, m, name)
                a["alias_of"] = m["alias_of"]
    return {"natives": out, "rejected": dict(rejected), "enum_sizes": enum_sizes, "examples": examples}
