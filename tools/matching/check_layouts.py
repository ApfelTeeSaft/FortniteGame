"""Check the class and struct layouts declared in Classes.gen.h against the reference.

tools/codegen/uht_classes.py declares every reflected class with its recovered size, and the
structs and delegate types their members use (tools/codegen/uht_layouts.py): reflected properties
at their offsets, opaque byte arrays over the other bytes. This reads the emitted header back and
checks each claim against evidence from the reference:

* sizeof(C) of a class, the "// sizeof(C) = 0x..." of its last opaque array (else the end of its
  fields), must equal
  - the size GetPrivateStaticClass passes to GetPrivateStaticClassBody (decoded from the
    decrypted image), and
  - the size in the class's AutoInitialize registration record (analysis/unity-order.json);
* sizeof(S) of a struct must equal SizeOf of its FStructParams, its alignment (alignas, else the
  largest alignment of its typed members and base) AlignOf, and its base struct the struct
  SuperFunc names;
* the declared fields must tile the class or struct (in a struct, alignment padding before a
  member or at the end is left to the compiler): each opaque array named Opaque_<X> starts at
  X and each member at the "+0x.." of its comment, without gaps or overlaps, up to its sizeof;
* a member commented "reflected property" must be a reflected property of that name at that
  offset, a static array of its ArrayDim (a bool: the byte its SetBit function writes; a
  bitfield: the bit). A member typed as a generated struct must be a struct property of that
  struct; one typed as a delegate a delegate property whose signature function names that type;
* a member commented "not reflected" must be the operand of a native accessor of the class or a
  descendant (analysis/functions-native-accessors.json): the native's one load or store
  addresses [rcx + offset], or a member of a generated struct that the engine header declares,
  or the reference's own struct code shows, at that offset (tools/codegen/uht_layouts.py
  ENGINE_MEMBERS).

Usage: python tools/matching/check_layouts.py [--report <json>]   (exit 1 on a failure)
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "matching"))
sys.path.insert(0, str(ROOT / "tools" / "codegen"))
import capstone  # noqa: E402
from compare import load_decrypted  # noqa: E402
from manifest_io import expand  # noqa: E402
from pe import PEImage  # noqa: E402
import uht_accessors  # noqa: E402
import uht_exec  # noqa: E402
import uht_layouts  # noqa: E402
import uht_props  # noqa: E402
from uht_classes import decode_gpsc  # noqa: E402

HEADER = ROOT / "FortniteGameCode" / "Source" / "Generated" / "UHT" / "Classes.gen.h"
ACCESSORS = ROOT / "analysis" / "functions-native-accessors.json"
STRUCTS = ROOT / "analysis" / "functions-uht-structs.json"
UNITY_ORDER = ROOT / "analysis" / "unity-order.json"

CLASS = re.compile(r"^class (\w+)(?: : public (\w+))?$")
STRUCT = re.compile(r"^struct (?:alignas\((\d+)\) )?(F\w+)(?: : public (F\w+))?$")
DELEGATE = re.compile(r"^\t?class (F\w+) : public TBaseDynamic(Multicast)?Delegate<.*> \{\};  // (\w+)__DelegateSignature$")
OPAQUE = re.compile(r"^\tunsigned char (Opaque(?:_([0-9A-F]+))?)\[0x([0-9A-F]+)\];"
                    r"(?:\s*// sizeof\((\w+)\) = 0x([0-9A-F]+)( \(not recovered\))?)?")
EMPTY = re.compile(r"^\t// sizeof\((\w+)\) = 0x1 \(no members\)$")
TAIL = re.compile(r"^\t// sizeof\((\w+)\) = 0x([0-9A-F]+) \(tail padding\)$")
MEMBER = re.compile(r"^\t(.+?) (\w+)(?:\[(\d+)\])?(?: = [^;]+)?;  // \+0x([0-9A-F]+), (reflected property|not reflected;.*)$")
BYTES = re.compile(r"^\tunsigned char (?!Opaque)(\w+)\[0x([0-9A-F]+)\];  // \+0x([0-9A-F]+), reflected property \((.*)\)$")
ENUM = re.compile(r"^enum class (\w+) : (\w+) \{\};$")
INTRINSIC = re.compile(r"^\t(.+?) (\w+);  // \+0x([0-9A-F]+)$")
BITS = re.compile(r"^\t(uint8|uint32) (\w+) : 1;  // \+0x([0-9A-F]+) bit (\d+), reflected property$")
SCALAR = {"bool": 1, "int8": 1, "uint8": 1, "int16": 2, "uint16": 2, "int32": 4, "uint32": 4,
          "float": 4, "int64": 8, "uint64": 8, "double": 8}


ENUM_SIZES: dict[str, int | None] = {}
DELEGATES: dict[str, tuple[bool, str]] = {}   # type -> (multicast, signature function name)
DELEGATE_LINES = [0]   # declarations (a name nested in several classes counts once per class)


def parse_header() -> dict[str, dict]:
    """Each class's and struct's base, data fields in declaration order and stated size."""
    out, cur = {}, None
    for line in HEADER.read_text(encoding="utf-8").splitlines():
        m = DELEGATE.match(line)
        if m:
            DELEGATES[m.group(1)] = (bool(m.group(2)), m.group(3))
            DELEGATE_LINES[0] += 1
            continue
        m = CLASS.match(line)
        if m:
            cur = out.setdefault(m.group(1), {"kind": "class", "base": m.group(2), "fields": [], "size": None,
                                              "not_recovered": False})
            continue
        m = STRUCT.match(line)
        if m:
            cur = out.setdefault(m.group(2), {"kind": "struct", "base": m.group(3), "fields": [], "size": None,
                                              "not_recovered": False,
                                              "alignas": int(m.group(1)) if m.group(1) else None})
            continue
        m = ENUM.match(line)
        if m:
            ENUM_SIZES[m.group(1)] = SCALAR.get(m.group(2))
            continue
        if cur is None:
            continue
        if line.startswith("};"):
            cur = None
            continue
        if EMPTY.match(line):
            cur["size"] = 1
            continue
        m = TAIL.match(line)
        if m:
            cur["size"] = int(m.group(2), 16)
            continue
        m = BYTES.match(line)
        if m:
            cur["fields"].append(("bytes", int(m.group(3), 16), int(m.group(2), 16), m.group(1)))
            continue
        m = OPAQUE.match(line)
        if m:
            start = int(m.group(2), 16) if m.group(2) else None
            cur["fields"].append(("opaque", start, int(m.group(3), 16), m.group(1)))
            if m.group(5):
                cur["size"] = int(m.group(5), 16)
                cur["not_recovered"] = bool(m.group(6))
            continue
        m = MEMBER.match(line)
        if m:
            cur["fields"].append(("member", int(m.group(4), 16), m.group(1), m.group(2),
                                  m.group(5) == "reflected property", int(m.group(3) or 1)))
            continue
        m = BITS.match(line)
        if m:
            cur["fields"].append(("bit", int(m.group(3), 16), m.group(1), m.group(2), int(m.group(4))))
            continue
        m = INTRINSIC.match(line)
        if m:
            cur["fields"].append(("intrinsic", int(m.group(3), 16), m.group(1), m.group(2)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report")
    args = ap.parse_args()
    img = PEImage()
    dimg = load_decrypted(img)
    if dimg is None:
        print("needs the validated decrypted image (tools/matching/ingest_dump.py)", file=sys.stderr)
        return 1
    base = img.image_base
    allrf = {r.begin: r for r in img.runtime_functions()}
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    hdr = parse_header()
    order = json.loads(UNITY_ORDER.read_text(encoding="utf-8"))
    items = {it["name"]: it for u in order["units"] for it in u["items"] if it["kind"] == "class"}
    stats, failures = Counter(), []

    def fail(cls: str, what: str):
        failures.append({"class": cls, "check": what})
        stats["failures"] += 1

    # sizeof(C) as the reference passes it: GetPrivateStaticClass, through the StaticClass thunk.
    exe_size = {}
    for n, it in items.items():
        sc = int(it["static_class"], 16)
        b = dimg.read(sc, 5)
        g = sc + 5 + struct.unpack_from("<i", b, 1)[0] if b[0] == 0xE9 else None
        f = decode_gpsc(dimg.read(g, 0x200), g) if g in allrf else None
        if f and f.get("size") is not None:
            exe_size[n] = f["size"]

    # Reflected properties from the class's FClassParams (Z_Construct_UClass_<C>'s lea rdx record).
    zc = {n: int(it["constructor"], 16) for n, it in items.items() if it.get("constructor")}
    class_props: dict[str, list] = {}

    def cprops(n: str) -> list:
        if n not in class_props:
            class_props[n] = []
            r = zc.get(n)
            if r is not None:
                b = dimg.read(r, 0x30)
                i = b.find(b"\x48\x8d\x15")
                if i >= 0:
                    rec = r + i + 7 + struct.unpack_from("<i", b, i + 3)[0]
                    pp, np_ = struct.unpack("<Qi", dimg.read(rec + 0x28, 12))
                    if 0 < np_ < 4096:
                        class_props[n] = uht_props.decode(dimg, base, pp, np_)
        return class_props[n]

    # Structs: every FStructParams the classes' properties reach, and the fragment structs, read
    # through the records only (uht_layouts.Layouts.struct_detail / delegate_detail).
    names = uht_props.Names({}, {}, uht_exec.StructInfo(dimg, base))
    reader = uht_layouts.Layouts(dimg, base, md, names, {}, {}, lambda c: None)
    frag = [int(e["start_rva"], 16) for e in json.loads(STRUCTS.read_text(encoding="utf-8"))["functions"]]
    reader.collect([cprops(n) for n in hdr if hdr[n]["kind"] == "class"], frag)
    struct_recs: dict[str, list[dict]] = defaultdict(list)
    for d in reader.structs.values():
        if d is not None:
            struct_recs[d["name"]].append(d)

    def props(n: str) -> list:
        if hdr.get(n, {}).get("kind") == "struct":
            recs = struct_recs.get(n, [])
            return recs[0]["props"] if len(recs) == 1 else []
        return cprops(n)

    def type_layout(ctype: str) -> tuple[int, int] | None:
        """(sizeof, alignof) of a declared member type, where the header or shims define it."""
        if ctype in SCALAR:
            return SCALAR[ctype], SCALAR[ctype]
        if ctype.endswith("*") or ctype.startswith("TSubclassOf<"):
            return 8, 8
        if ctype.startswith("TEnumAsByte<"):
            return 1, 1
        if ctype in ENUM_SIZES:
            return (ENUM_SIZES[ctype], ENUM_SIZES[ctype]) if ENUM_SIZES[ctype] else None
        if ctype in DELEGATES:
            return uht_layouts.DELEGATE_SIZE
        if ctype in uht_layouts.PLAIN_TYPES:
            return uht_layouts.PLAIN_TYPES[ctype]
        t = ctype.split("<", 1)[0]
        if t in uht_layouts.TEMPLATE_TYPES and ctype.endswith(">"):
            return uht_layouts.TEMPLATE_TYPES[t]
        if hdr.get(ctype, {}).get("kind") == "struct":
            recs = struct_recs.get(ctype, [])
            return (recs[0]["size"], recs[0]["align"]) if len(recs) == 1 else None
        if ctype.startswith("F") and ctype[1:] in uht_props.MODELLED_STRUCTS:
            return uht_props.MODELLED_STRUCTS[ctype[1:]]
        if ctype in uht_layouts.SHIM_STRUCTS:
            return uht_layouts.SHIM_STRUCTS[ctype]
        return None

    def member_type_ok(ctype: str, p: dict) -> bool:
        """A generated struct or delegate type must be the one the property names."""
        if hdr.get(ctype, {}).get("kind") == "struct":
            if p["type"] != "Struct" or not p["func"]:
                return False
            d = reader.struct_detail(p["func"] - base)
            return d is not None and d["name"] == ctype
        if ctype in DELEGATES:
            multicast, sig = DELEGATES[ctype]
            d = reader.delegate_detail(p["func"] - base) if p["func"] else None
            return (p["type"] == ("MulticastDelegate" if multicast else "Delegate") and d is not None
                    and d["name"] == ctype and sig == ctype[1:])
        return True

    # Operands of the unreflected accessors, read from their own bytes.
    accessed = defaultdict(set)
    for e in expand(json.loads(ACCESSORS.read_text(encoding="utf-8"))):
        if e.get("member") != "unreflected":
            continue
        r = int(e["start_rva"], 16)
        ins = next(md.disasm(dimg.read(r, 16), r), None)
        mem = [o for o in (ins.operands if ins else ()) if o.type == capstone.x86.X86_OP_MEM]
        if mem and mem[0].mem.base == capstone.x86.X86_REG_RCX and mem[0].mem.index == 0:
            accessed[e["class"]].add(mem[0].mem.disp)

    def accessor_addresses(owner: str, off: int) -> bool:
        for cls, offs in accessed.items():
            c, seen = cls, set()
            while c and c not in seen:
                seen.add(c)
                if c == owner and off in offs:
                    return True
                c = hdr.get(c, {}).get("base")
        return False

    def padded(cursor: int, off: int, align: int) -> bool:
        """A field at off follows the previous one ending at cursor, with only the padding its
        alignment asks for in between (the generator declares no array for that)."""
        return off == cursor or (cursor < off < cursor + align and off % align == 0)

    def fields_end(n: str, check: bool = False) -> int | None:
        """Where the declared fields end, walking them from the base's size (a root class: after
        the vtable pointer; a root struct: 0). With check, each field's position and identity is
        checked. None when a field's size is not known here."""
        c = hdr[n]
        cursor = (declared(c["base"]) if c["base"] and not empty_struct(c["base"])
                  else 8 if c["kind"] == "class" and not c["base"] else 0)
        unit = None
        for f in c["fields"]:
            if f[0] == "opaque":
                _, start, length, name = f
                if start is not None:
                    if check and cursor is not None and start != cursor:
                        fail(n, f"{name} starts at 0x{start:X}, the previous field ends at 0x{cursor:X}")
                    cursor = start + length
                elif cursor is not None:
                    cursor += length
                unit = None
            elif f[0] == "bytes":
                _, off, length, name = f
                if check and cursor is not None and off != cursor:
                    fail(n, f"{name} at +0x{off:X}, the previous field ends at 0x{cursor:X}")
                cursor, unit = off + length, None
                if check:
                    if any(p["name"] == name and p["type"] != "Bool" and p["offset"] == off for p in props(n)):
                        stats[f"{c['kind']} members at their property offset"] += 1
                    else:
                        fail(n, f"{name} at +0x{off:X}: no reflected property of that name there")
            elif f[0] in ("member", "intrinsic"):
                off, ctype, name = f[1], f[2], f[3]
                lay = type_layout(ctype)
                if check and cursor is not None and not padded(cursor, off, lay[1] if lay else 1):
                    fail(n, f"{name} at +0x{off:X}, the previous field ends at 0x{cursor:X}")
                dim = f[5] if f[0] == "member" else 1     # a static array: Type Name[N]
                cursor = off + lay[0] * dim if lay else None
                unit = None
                if not check or f[0] == "intrinsic":
                    continue
                if lay and off % lay[1]:
                    fail(n, f"{name} at +0x{off:X}: misaligned for {ctype} (alignment {lay[1]})")
                if f[4]:
                    found = [p for c2 in chain(n, hdr) for p in props(c2)
                             if p["name"] == name and max(p["dim"], 1) == dim and (
                                 (p["type"] != "Bool" and p["offset"] == off)
                                 or (p["type"] == "Bool" and uht_accessors.bool_offset(dimg, base, p) == off))]
                    if not found:
                        fail(n, f"{name} at +0x{off:X}: no reflected property of that name there")
                    elif not member_type_ok(ctype, found[0]):
                        fail(n, f"{name} at +0x{off:X}: declared {ctype}, not the property's type")
                    else:
                        stats[f"{c['kind']} members at their property offset"] += 1
                        if ctype in DELEGATES:
                            stats["delegate members of their signature's type"] += 1
                        elif hdr.get(ctype, {}).get("kind") == "struct":
                            stats["struct-typed members of their property's struct"] += 1
                elif accessor_addresses(n, off):
                    stats["unreflected members at an accessor's operand"] += 1
                elif any(e[:3] == (off, ctype, name) for e in uht_layouts.ENGINE_MEMBERS.get(n, [])):
                    stats["unreflected members an engine header declares"] += 1
                else:
                    fail(n, f"{name} at +0x{off:X}: no native accessor addresses it")
            elif f[0] == "bit":
                _, off, ut, name, bit = f
                w = 1 if ut == "uint8" else 4
                if unit != off:
                    if check and cursor is not None and not padded(cursor, off, w):
                        fail(n, f"bitfield unit +0x{off:X}, the previous field ends at 0x{cursor:X}")
                    cursor, unit = off + w, off
                if not check:
                    continue
                ok = any(p["name"] == name and p["type"] == "Bool"
                         and uht_accessors.bitfield_bit(dimg, base, md, p) == (off * 8 + bit, w)
                         for c2 in chain(n, hdr) for p in props(c2))
                if ok:
                    stats[f"{c['kind']} bitfields at their SetBit bit"] += 1
                else:
                    fail(n, f"bitfield {name} at +0x{off:X} bit {bit}: not where its SetBit writes")
        return cursor

    def empty_struct(n: str) -> bool:
        """A struct base without data: MSVC gives it no bytes in the derived struct (empty base
        optimization)."""
        c = hdr.get(n)
        return (c is not None and c["kind"] == "struct" and not c["fields"] and c["size"] == 1
                and (not c["base"] or empty_struct(c["base"])))

    memo: dict[str, int | None] = {}

    def declared(n: str | None, depth: int = 0) -> int | None:
        """sizeof as the header declares it: the last opaque array's comment, else the end of the
        fields, else (adding no bytes) the base's; a struct the shims define: its modelled size."""
        if n is None or depth > 64:
            return None
        if n not in hdr:
            # A base struct a shim defines: its modelled size, else its FStructParams SizeOf.
            if not n.startswith("F"):
                return None
            recs = struct_recs.get(n, [])
            return (uht_props.MODELLED_STRUCTS.get(n[1:], (None,))[0]
                    or (recs[0]["size"] if len(recs) == 1 else None))
        if n not in memo:
            c = hdr[n]
            memo[n] = (c["size"] if c["size"] is not None
                       else fields_end(n) if c["fields"] else declared(c["base"], depth + 1))
        return memo[n]

    def natural_alignment(n: str) -> int | None:
        c = hdr[n]
        aligns = [1]
        if c["base"]:
            bl = type_layout(c["base"])
            if bl is None:
                return None
            aligns.append(bl[1])
        for f in c["fields"]:
            if f[0] == "member":
                lay = type_layout(f[2])
                if lay is None:
                    return None
                aligns.append(lay[1])
            elif f[0] == "bit":
                aligns.append(1 if f[2] == "uint8" else 4)
        return max(aligns)

    for n, c in sorted(hdr.items()):
        size = declared(n)
        if size is None and c["kind"] == "class" and n not in items and n.startswith("I"):
            stats["native interfaces (vtable only, no UClass size)"] += 1
            continue
        if size is None:
            fail(n, "the header's declaration does not determine sizeof")
            continue
        if c["kind"] == "struct":
            recs = struct_recs.get(n, [])
            if len(recs) != 1:
                fail(n, f"{len(recs)} FStructParams records of that name")
                continue
            d = recs[0]
            stats["structs"] += 1
            if d["size"] == size:
                stats["struct sizeof equals FStructParams SizeOf"] += 1
            else:
                fail(n, f"sizeof 0x{size:X}, FStructParams SizeOf 0x{d['size']:X}")
            align = c["alignas"] or natural_alignment(n)
            if align is None:
                stats["struct alignment not determined here"] += 1
            elif align == d["align"]:
                stats["struct alignment equals FStructParams AlignOf"] += 1
            else:
                fail(n, f"alignment {align}, FStructParams AlignOf {d['align']}")
            sup = reader.structs.get(d["super"]) if d["super"] else None
            if (sup["name"] if sup else None) != c["base"]:
                fail(n, f"base {c['base']}, SuperFunc names {sup['name'] if sup else None}")
        else:
            stats["classes"] += 1
            stats["classes adding no bytes (sizeof of the superclass)"] += not c["fields"]
            if c["not_recovered"]:
                stats["size not recovered (placeholder, not checked)"] += 1
                continue
            if n in exe_size:
                if exe_size[n] == size:
                    stats["sizeof equals GetPrivateStaticClass"] += 1
                else:
                    fail(n, f"sizeof 0x{size:X}, GetPrivateStaticClass passes 0x{exe_size[n]:X}")
            else:
                stats["GetPrivateStaticClass not decoded (size from the header only)"] += 1
            rec = items.get(n, {}).get("sizeof")
            if rec is not None:
                if rec == size:
                    stats["sizeof equals the AutoInitialize record"] += 1
                else:
                    fail(n, f"sizeof 0x{size:X}, AutoInitialize record 0x{rec:X}")
        if not c["fields"]:
            continue
        end = fields_end(n, check=True)
        if end is None:
            stats[f"{c['kind']} field walk stops at a member type sized elsewhere"] += 1
        elif end != size and not (c["kind"] == "struct" and len(struct_recs.get(n, [])) == 1
                                  and padded(end, size, struct_recs[n][0]["align"])):
            fail(n, f"fields end at 0x{end:X}, sizeof 0x{size:X}")
        else:
            stats[f"{c['kind']}es whose fields tile them exactly" if c["kind"] == "class"
                  else "structs whose fields tile them exactly"] += 1
    stats["delegate types declared"] = DELEGATE_LINES[0]

    summary = dict(sorted(stats.items()))
    print(json.dumps(summary, indent=1))
    for f in failures[:40]:
        print(f"FAIL {f['class']}: {f['check']}")
    if args.report:
        Path(args.report).write_text(json.dumps({"summary": summary, "failures": failures}, indent=1) + "\n",
                                     encoding="utf-8")
    return 1 if failures else 0


def chain(n: str, hdr: dict) -> list[str]:
    out, seen = [], set()
    while n and n not in seen:
        seen.add(n)
        out.append(n)
        n = hdr.get(n, {}).get("base")
    return out


if __name__ == "__main__":
    raise SystemExit(main())
