"""Locate the helper functions that generated-unit code calls, and list them as manifest entries.

Exec thunks and the other generated functions call compiler-generated special members and
template instances that their own objects define as COMDATs: a struct's implicit destructor,
copy constructor or move assignment, a `TArray<T>` or `TMap<K, V>` destructor. The reference
calls its copy of each. compare.py resolves such a call only through independent evidence; with
none, the caller stays `relocation-equivalent` although its bytes are identical.

This lists those helpers. Starting from every entry of the generated-unit manifests, it follows
each relocation to a function symbol defined in the entry's own object that no manifest names,
and from a placed helper to its own callees in the same way. A helper is placed where its masked
bytes (every relocation field masked, trailing int3 padding dropped) equal exactly one primary
.pdata function of the same length, the rule tools/engine/map.py uses for engine functions, and
only where no manifest already claims that address. compare.py then decides each match from the
helper's own bytes; an exactly matched helper is evidence for the calls to it.

Where the bytes are not unique, or the helper is a leaf without .pdata, a struct's special
member is placed by the reference's own TCppStructOps<S> (named by the struct's FStructParams
StructOpsFunc, tools/codegen/uht_struct_defaults.py) if our body equals the bytes there:
- `S::~S` at the target of Destruct (slot 5) when its body is only `mov rcx, rdx / jmp`;
- `S::S()` at the target of Construct (slot 3) when its body is the null check and
  `mov rcx, rdx / jmp`, or the null check, zeroing Dest (`xor edx, edx / mov r8d, size /
  call`) and one call with Dest in rcx (value-initialization of an implicit constructor).
A leaf placed this way must lie outside every .pdata range (outside the denominator).
Two more struct-ops rules choose among identical candidates:
- a container's destructor (TArray, TSet, TMap) at the function S's Destruct calls on a member
  that Classes.gen.h declares with exactly that type (`lea rcx, [Dest+off] / call`);
- `S::operator=(S&&)`, when exactly two candidates remain and S's Copy (slot 19) calls one of
  them per element (the copy assignment): the other;
- any other member of a container (`TArray::ResizeForCopy`, ...) at the candidate S's Copy
  calls, where S has a member of exactly that container type (its assignment, inlined).
A helper whose bytes equal exactly one .pdata function that another manifest already claims
(an identical COMDAT the linker folded there) is listed under "icf_copies" for that address;
compare.py checks it there as it does tools/engine/map.py's ICF copies.

    python tools/matching/map_callees.py      # after the build, before compare.py

Writes analysis/functions-uht-callees.json.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bisect  # noqa: E402
import re  # noqa: E402
import struct  # noqa: E402

from capstone import CS_ARCH_X86, CS_MODE_64, Cs, x86  # noqa: E402
from coff import CoffObject  # noqa: E402
from compare import load_decrypted  # noqa: E402
from locate import PdataIndex, masked  # noqa: E402
from manifest_io import dump_compact, expand  # noqa: E402
from pe import REPO_ROOT, PEImage  # noqa: E402

ANALYSIS = REPO_ROOT / "analysis"
OBJ_ROOT = REPO_ROOT / "FortniteGameCode" / "Build" / "ClientShipping" / "obj"
OUT = ANALYSIS / "functions-uht-callees.json"
# Manifests whose entries are compiled from FortniteGameCode/Source/Generated.
GENERATED = ("functions-uht-*.json", "functions-native-accessors.json", "functions-attribute-getters.json",
             "functions-vector-constants.json")


def load_entries(path: Path) -> list[dict]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(doc, list):
        return doc
    dflt = doc.get("entry_defaults", {})
    out = []
    for r in expand(doc):
        r = dict(r)
        for k in ("object", "symbol", "source"):
            if k not in r and k in dflt:
                try:
                    r[k] = dflt[k].format(**r)
                except (KeyError, IndexError):
                    pass
        out.append(r)
    return out


def demangle(symbols: list[str]) -> dict[str, str]:
    sys.path.insert(0, str(REPO_ROOT / "tools" / "engine"))
    import map as engine_map  # noqa: E402  (undname through the v140 environment)
    return engine_map.demangle(symbols)


_MD = Cs(CS_ARCH_X86, CS_MODE_64)
_MD.detail = True
SPECIAL = re.compile(r"^\?\?([01])(\w+)@@QEAA@XZ$")    # S::S() / S::~S() of a struct at namespace scope


def struct_ops_vtable(dimg, base: int, zc: int) -> int | None:
    """The TCppStructOps<S> vtable, from S's Z_Construct_UScriptStruct (lea rdx, FStructParams)."""
    rec = None
    for i in _MD.disasm(dimg.read(zc, 64), zc):
        if i.mnemonic == "lea" and i.operands[0].reg == x86.X86_REG_RDX and i.operands[1].mem.base == x86.X86_REG_RIP:
            rec = i.address + i.size + i.operands[1].mem.disp
            break
        if i.mnemonic in ("ret", "jmp", "call"):
            break
    if rec is None:
        return None
    ops_va, = struct.unpack("<Q", dimg.read(rec + 0x10, 8))
    if not ops_va:
        return None
    sys.path.insert(0, str(REPO_ROOT / "tools" / "codegen"))
    import uht_struct_defaults  # noqa: E402
    return uht_struct_defaults._lea_rip(dimg, ops_va - base)


def ops_target(dimg, base: int, vt: int, kind: str) -> int | None:
    """The function S's Construct ("0") or Destruct ("1") hands Dest to, for the bodies the module
    docstring lists; None for any other body."""
    fn, = struct.unpack("<Q", dimg.read(vt + (3 if kind == "0" else 5) * 8, 8))
    if not fn:
        return None
    fn -= base
    ins = list(_MD.disasm(dimg.read(fn, 96), fn))[:14]
    ops = [(i.mnemonic, i.op_str) for i in ins]

    def imm(i) -> int | None:
        return i.operands[0].imm if i.operands and i.operands[0].type == x86.X86_OP_IMM else None

    if kind == "1":
        return imm(ins[1]) if ops[:1] == [("mov", "rcx, rdx")] and ops[1][0] == "jmp" else None
    if ops[:1] != [("test", "rdx, rdx")] or ops[1][0] != "je":
        return None
    if ops[2] == ("mov", "rcx, rdx") and ops[3][0] == "jmp":
        return imm(ins[3])
    # push rbx / sub rsp, N / mov rbx, rdx / mov r8d, size / mov rcx, rbx / xor edx, edx / call (zero) /
    # mov rcx, rbx / call T / add rsp, N / pop rbx / ret
    want = [("push", "rbx"), ("sub", None), ("mov", "rbx, rdx"), ("mov", "r8d, "), ("mov", "rcx, rbx"),
            ("xor", "edx, edx"), ("call", None), ("mov", "rcx, rbx"), ("call", None), ("add", None),
            ("pop", "rbx"), ("ret", "")]
    body = ops[2:2 + len(want)]
    if len(body) != len(want) or not all(
            m == wm and (ws is None or (s == ws if ws == "" else s.startswith(ws)))
            for (m, s), (wm, ws) in zip(body, want)):
        return None
    return imm(ins[10])


MEMBER = re.compile(r"^\t(.+?) (\w+)(?: = [^;]*)?;  // \+0x([0-9A-F]+), ")
STRUCT = re.compile(r"^struct (?:alignas\(\d+\) )?(\w+)(?: : public \w+)?$")
MOVE_ASSIGN = re.compile(r"^\?\?4(\w+)@@QEAAAEAU0@\$\$QEAU0@@Z$")


def header_members() -> dict[str, dict[int, str]]:
    """Generated struct -> {offset: C++ type without spaces} of its typed members (Classes.gen.h)."""
    out: dict[str, dict[int, str]] = {}
    cur = None
    for line in (REPO_ROOT / "FortniteGameCode" / "Source" / "Generated" / "UHT" / "Classes.gen.h").read_text(
            encoding="utf-8").splitlines():
        m = STRUCT.match(line)
        if m:
            cur = out.setdefault(m.group(1), {})
            continue
        if line.startswith("};"):
            cur = None
        elif cur is not None and (m := MEMBER.match(line)):
            cur[int(m.group(3), 16)] = m.group(1).replace(" ", "")
    return out


def template_args(name: str) -> tuple[str, list[str]]:
    """'TMapBase<struct K,float,...>::~TMapBase<...>' -> ('TMapBase', ['K', 'float', ...])."""
    depth, cut = 0, len(name)
    for k, ch in enumerate(name):      # the qualifier ends at the first :: outside the template
        depth += (ch == "<") - (ch == ">")
        if depth == 0 and name.startswith("::", k):
            cut = k
            break
    head = name[:cut]
    if "<" not in head:
        return head, []
    base, rest = head.split("<", 1)
    args, depth, cur = [], 0, ""
    for ch in rest[:rest.rfind(">")]:
        if ch == "," and depth == 0:
            args.append(cur)
            cur = ""
            continue
        depth += (ch == "<") - (ch == ">")
        cur += ch
    args.append(cur)
    clean = [a.strip().removeprefix("struct ").removeprefix("class ").replace(" ", "") for a in args]
    return base, clean


def container_type(name: str, destructor: bool = True) -> str | None:
    """The container type (without spaces) a demangled container destructor belongs to; with
    destructor=False, the one any other member function (ResizeForCopy, ...) belongs to."""
    if ("::~" in name) != destructor:
        return None
    base, args = template_args(name)
    if base == "TArray" and len(args) == 2 and args[1] == "FDefaultAllocator":
        return f"TArray<{args[0]}>"
    if base == "TMapBase" and len(args) >= 2:
        return f"TMap<{args[0]},{args[1]}>"
    if base == "TSet" and args:
        return f"TSet<{args[0]}>"
    return None


def destruct_member_calls(dimg, base: int, vt: int) -> dict[int, int]:
    """{member offset: callee} of the calls S's Destruct makes with rcx = Dest + offset."""
    fn, = struct.unpack("<Q", dimg.read(vt + 5 * 8, 8))
    if not fn:
        return {}
    fn -= base
    dest, pending, out = {"rdx"}, None, {}
    for i in _MD.disasm(dimg.read(fn, 256), fn):
        if i.mnemonic in ("ret", "jmp"):
            break
        ops = i.operands
        if i.mnemonic == "mov" and len(ops) == 2 and ops[0].type == ops[1].type == x86.X86_OP_REG \
                and i.reg_name(ops[1].reg) in dest:
            if i.reg_name(ops[0].reg) == "rcx":
                pending = 0
            else:
                dest.add(i.reg_name(ops[0].reg))
        elif i.mnemonic == "lea" and ops[0].type == x86.X86_OP_REG and i.reg_name(ops[0].reg) == "rcx" \
                and ops[1].mem.index == 0 and i.reg_name(ops[1].mem.base) in dest:
            pending = ops[1].mem.disp
        elif i.mnemonic == "call":
            if pending is not None and ops[0].type == x86.X86_OP_IMM:
                out.setdefault(pending, ops[0].imm)
            pending = None
            dest -= {"rax", "rcx", "rdx", "r8", "r9", "r10", "r11"}
    return out


def copy_callees(dimg, base: int, vt: int) -> set[int]:
    """The direct calls in S's Copy (slot 19): the copy assignment it applies per element."""
    fn, = struct.unpack("<Q", dimg.read(vt + 19 * 8, 8))
    if not fn:
        return set()
    fn -= base
    out = set()
    for i in _MD.disasm(dimg.read(fn, 256), fn):
        if i.mnemonic == "ret":
            break
        if i.mnemonic == "call" and i.operands[0].type == x86.X86_OP_IMM:
            out.add(i.operands[0].imm)
    return out


def main() -> int:
    img = PEImage()
    dimg = load_decrypted(img)
    if dimg is None:
        print("needs the validated decrypted image", file=sys.stderr)
        return 1
    stats: Counter = Counter()
    taken: dict[int, str] = {}
    named: set[str] = set()
    seeds: list[tuple[str, str]] = []
    for path in sorted(ANALYSIS.glob("functions*.json")):
        if path == OUT:
            continue
        generated = any(path.match(p) for p in GENERATED)
        for r in load_entries(path):
            if not isinstance(r.get("start_rva"), str):   # not located (functions.json keeps a few)
                continue
            taken.setdefault(int(r["start_rva"], 16), path.name)
            if r.get("symbol"):
                named.add(r["symbol"])
            if generated and r.get("object") and r.get("symbol"):
                seeds.append((r["object"], r["symbol"]))

    objects: dict[str, CoffObject] = {}

    def obj(rel: str) -> CoffObject | None:
        if rel not in objects:
            p = OBJ_ROOT / rel
            objects[rel] = CoffObject(p) if p.exists() else None
        return objects[rel]

    ix = PdataIndex(img, dimg)
    struct_zc = {}
    sm = ANALYSIS / "functions-uht-structs.json"
    if sm.exists():
        for r in load_entries(sm):
            if r["name"].startswith("Z_Construct_UScriptStruct_"):
                struct_zc[r["name"][len("Z_Construct_UScriptStruct_"):]] = int(r["start_rva"], 16)
    ranges = sorted((rf.begin, rf.end) for rf in img.runtime_functions())
    starts = [b for b, _ in ranges]

    def in_pdata(rva: int, n: int) -> bool:
        k = bisect.bisect_right(starts, rva + n - 1) - 1
        while k >= 0 and ranges[k][1] > rva - 0x10000:
            if ranges[k][0] < rva + n and ranges[k][1] > rva:
                return True
            k -= 1
        return False

    members = header_members()
    demangled: dict[str, str] = {}

    def by_struct_ops(sym: str, data: bytes, mask: bytearray, hits: list[int]) -> tuple[int, str] | None:
        if len(hits) == 2 and (mm := MOVE_ASSIGN.match(sym)) and mm.group(1) in struct_zc:
            vt = struct_ops_vtable(dimg, img.image_base, struct_zc[mm.group(1)])
            copies = copy_callees(dimg, img.image_base, vt) if vt is not None else set()
            rest = [h for h in hits if h not in copies]
            if len(rest) == 1 and len(copies & set(hits)) == 1:
                return (rest[0], f"masked bytes identical to two .pdata functions; TCppStructOps<{mm.group(1)}>::Copy "
                                 "calls the other per element (the copy assignment)")
            return None
        if len(hits) > 1:
            if sym not in demangled:
                demangled.update(demangle([sym]))
            ctype = container_type(demangled.get(sym, ""))
            found = set()
            for s, mem in members.items() if ctype else ():
                for off, ct in mem.items():
                    if ct == ctype and s in struct_zc:
                        vt = struct_ops_vtable(dimg, img.image_base, struct_zc[s])
                        tgt = destruct_member_calls(dimg, img.image_base, vt).get(off) if vt is not None else None
                        if tgt in hits:
                            found.add((tgt, s, off))
            if len({f[0] for f in found}) == 1:
                tgt, s, off = sorted(found)[0]
                return (tgt, f"masked bytes identical to {len(hits)} .pdata functions; TCppStructOps<{s}>::Destruct "
                             f"calls this one on its {ctype} member at +0x{off:X}")
            if ctype:
                return None
            # Another member of a container (ResizeForCopy, ...): the candidate a struct's Copy
            # calls, where the struct holds exactly that container (its assignment, inlined).
            ctype = container_type(demangled.get(sym, ""), destructor=False)
            found = set()
            for s, mem in members.items() if ctype else ():
                if ctype in mem.values() and s in struct_zc:
                    vt = struct_ops_vtable(dimg, img.image_base, struct_zc[s])
                    for tgt in (copy_callees(dimg, img.image_base, vt) if vt is not None else set()) & set(hits):
                        found.add((tgt, s))
            if len({f[0] for f in found}) == 1:
                tgt, s = sorted(found)[0]
                return (tgt, f"masked bytes identical to {len(hits)} .pdata functions; TCppStructOps<{s}>::Copy "
                             f"calls this one (the assignment of its {ctype} member)")
            if ctype:
                return None
        m = SPECIAL.match(sym)
        if not m or m.group(2) not in struct_zc:
            return None
        vt = struct_ops_vtable(dimg, img.image_base, struct_zc[m.group(2)])
        t = ops_target(dimg, img.image_base, vt, m.group(1)) if vt is not None else None
        if t is None:
            return None
        try:
            ref = dimg.read(t, len(data))
        except ValueError:
            return None
        if not all(k or a == b for a, b, k in zip(data, ref, mask)):
            return None
        slot = "Construct" if m.group(1) == "0" else "Destruct"
        if t in ix.extent:
            return (t, f"TCppStructOps<{m.group(2)}>::{slot} hands Dest to it; masked bytes identical there") \
                if ix.extent[t] - t == len(data) else None
        if in_pdata(t, len(data)):
            return None
        return (t, f"TCppStructOps<{m.group(2)}>::{slot} hands Dest to it; masked bytes identical there "
                   "(a leaf without .pdata)")
    placed: dict[str, tuple] = {}   # symbol -> (rva, object, size, evidence or None)
    icf: dict[str, list[dict]] = {}   # an address another manifest claims -> helpers identical to it
    seen: set[str] = set()
    queue = list(seeds)
    while queue:
        rel, sym = queue.pop()
        o = obj(rel)
        if o is None:
            stats["object missing"] += 1
            continue
        fi = o.function_index()
        if sym not in fi:
            continue
        _, relocs = o.function_bytes(sym)
        for r in relocs:
            callee = r.symbol
            if callee in seen or callee in named or callee not in fi:
                continue
            seen.add(callee)
            data, mask = masked(o, callee)
            hits = [h for h in ix.find(data, mask)]
            why = None
            if len(hits) != 1:
                found = by_struct_ops(callee, data, mask, hits)
                if found is None:
                    stats["not unique" if hits else "no identical .pdata function"] += 1
                    continue
                hits, why = [found[0]], found[1]
                stats["placed by struct ops"] += 1
            if hits[0] in taken:
                if why is None:   # the only identical function, already another manifest's: an ICF copy
                    icf.setdefault(f"0x{hits[0]:08X}", []).append({"object": rel, "symbol": callee})
                    stats["ICF copy of another manifest's entry"] += 1
                else:
                    stats[f"address already in {taken[hits[0]]}"] += 1
                continue
            if any(v[0] == hits[0] for v in placed.values()):
                stats["address already placed for another helper"] += 1
                continue
            placed[callee] = (hits[0], rel, len(data), why)
            stats["placed"] += 1
            queue.append((rel, callee))

    names = demangle(sorted(placed)) if placed else {}
    entries = []
    for sym, (rva, rel, size, why) in sorted(placed.items(), key=lambda kv: kv[1][0]):
        unit = Path(rel).name.removesuffix(".obj")
        src = f"FortniteGameCode/Source/{Path(rel).parent.as_posix().removeprefix('Source/')}/{unit}.cpp"
        e = {"start_rva": f"0x{rva:08X}", "end_rva": f"0x{ix.extent.get(rva, rva + size):08X}",
             "name": names.get(sym, sym), "source": src, "object": rel, "symbol": sym}
        if why:
            e["evidence"] = why
        entries.append(e)
    dump_compact(OUT, {
        "schema_version": 1, "generated_by": "tools/matching/map_callees.py",
        "evidence": ("Compiler-generated special members and template instances that generated-unit code "
                     "calls, defined as COMDATs in the caller's object (Classes.gen.h structs, shim "
                     "containers). Each is placed where its masked bytes equal exactly one primary .pdata "
                     "function of the same length that no other manifest claims, or where the struct's "
                     "TCppStructOps names it (an entry's evidence); compare.py decides each match. "
                     "icf_copies: helpers identical to a function another manifest already lists, checked "
                     "by compare.py at that entry's address."),
        "entry_defaults": {"category": "uht-helper", "name_confidence": "high-confidence inferred",
                           "reference_state": "decrypted", "compact": True},
        "icf_copies": {k: icf[k] for k in sorted(icf)},
        "functions": entries})
    print(dict(sorted(stats.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
