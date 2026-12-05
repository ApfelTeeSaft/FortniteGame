"""Default member values of the generated structs, read from the reference's own construction.

A struct's FStructParams names its StructOpsFunc (Z_Construct_UScriptStruct_<S>_Statics::
NewStructOps, +0x10), which allocates a UScriptStruct::TCppStructOps<S>. Slot 3 of that class's
vtable is ICppStructOps::Construct, `new (Dest) S` (UObject/Class.h, 4.20): S's default
constructor, inlined. When that body is nothing but stores of constants into Dest (after the
placement-new null check), the stores are what S's member initializers write:

    test rdx, rdx / je ret / xor eax, eax / mov byte ptr [rdx], 0x17 / mov [rdx+8], rax / ... / ret

A body with anything else (a call, a computed value) is not decoded. Which member a store
belongs to, and whether its type's own constructor already writes it, is decided by the
caller (tools/codegen/uht_layouts.py, Layouts.struct_initializers).
"""
from __future__ import annotations

import struct

from capstone import CS_ARCH_X86, CS_MODE_64, Cs, x86

_MD = Cs(CS_ARCH_X86, CS_MODE_64)
_MD.detail = True

CONSTRUCT_SLOT = 3          # ~ICppStructOps, HasNoopConstructor, HasZeroConstructor, Construct
STORES = ("mov", "movups", "movdqu", "movaps", "movdqa", "movss", "movsd", "movq")


def _lea_rip(dimg, rva: int, limit: int = 64) -> int | None:
    """The first rip-relative lea target in a short function (NewStructOps: the vtable)."""
    for i in _MD.disasm(dimg.read(rva, limit), rva):
        if i.mnemonic == "lea" and i.operands[1].type == x86.X86_OP_MEM \
                and i.operands[1].mem.base == x86.X86_REG_RIP:
            return i.address + i.size + i.operands[1].mem.disp
        if i.mnemonic in ("ret", "jmp"):
            break
    return None


def construct_rva(dimg, base: int, rec: int) -> int | None:
    """S's TCppStructOps::Construct, from the FStructParams record at rec."""
    ops_va, = struct.unpack("<Q", dimg.read(rec + 0x10, 8))
    if not ops_va:
        return None
    vt = _lea_rip(dimg, ops_va - base)
    if vt is None:
        return None
    fn, = struct.unpack("<Q", dimg.read(vt + CONSTRUCT_SLOT * 8, 8))
    return fn - base if fn else None


def construct_tailcall(dimg, base: int, rec: int) -> int | None:
    """The RVA Construct tail-calls when its body is only the null check and `jmp S::S`
    (test rdx, rdx / je / mov rcx, rdx / jmp): S's default constructor is not inlined there, so
    it is out of line (defined in a .cpp, or too large to inline). None for any other body."""
    rva = construct_rva(dimg, base, rec)
    if rva is None:
        return None
    ins = list(_MD.disasm(dimg.read(rva, 32), rva))[:4]
    if len(ins) == 4 and ins[0].mnemonic == "test" and ins[0].op_str == "rdx, rdx" and ins[1].mnemonic == "je" \
            and ins[2].mnemonic == "mov" and ins[2].op_str == "rcx, rdx" and ins[3].mnemonic == "jmp" \
            and ins[3].operands[0].type == x86.X86_OP_IMM:
        return ins[3].operands[0].imm
    return None


VOLATILE = {"rax", "rcx", "rdx", "r8", "r9", "r10", "r11"} | {f"xmm{k}" for k in range(6)}


def construct_stores(dimg, base: int, rec: int, calls: dict[int, int] | None = None,
                     copies: dict[int, tuple[int, int]] | None = None) \
        -> dict[int, tuple[int, int]] | None:
    """{offset: (size, value)} of every store Construct makes into Dest, or None when the body
    is not only constant stores. An empty dict: the constructor writes nothing.

    With calls (a dict to fill), a body that also constructs members out of line is decoded:
    Dest kept in a callee-saved register (mov rbx, rdx), the frame set up and torn down, and
    `lea rcx, [Dest+off] / call` -- calls[off] = the callee's RVA (FText's constructor at +off).

    With copies (a dict to fill), a store of a value loaded from a fixed address is accepted too
    (`movsd xmm0, [rip+X] / movsd [rdx+off], xmm0`): copies[off] = (size, X), a member that is
    initialized from a global constant (FVector::ZeroVector)."""
    rva = construct_rva(dimg, base, rec)
    if rva is None:
        return None
    regs: dict[str, int] = {}       # register -> known constant (a zeroed xmm: 0)
    dest = {"rdx"}                  # registers holding Dest (64-bit names)
    rcx_off = None                  # Dest offset rcx was pointed at, for the next call
    stores: dict[int, tuple[int, int]] = {}
    frame = ("push", "pop", "sub", "add")

    def holds_dest(i, reg) -> bool:
        return bool(reg) and _full(i, reg) in dest

    for n, i in enumerate(_MD.disasm(dimg.read(rva, 512), rva)):
        ops = i.operands
        if i.mnemonic == "ret":
            return stores
        if n == 0 and i.mnemonic == "test" and ops[0].type == x86.X86_OP_REG and ops[0].reg == x86.X86_REG_RDX:
            continue
        if n == 1 and i.mnemonic == "je":
            continue
        if calls is not None:
            if i.mnemonic in frame and (i.mnemonic in ("push", "pop") or (
                    ops[0].type == x86.X86_OP_REG and ops[0].reg == x86.X86_REG_RSP and ops[1].type == x86.X86_OP_IMM)):
                if i.mnemonic == "pop":
                    dest.discard(_full(i, ops[0].reg))
                continue
            # A callee-saved register spilled to the frame, and reloaded at the end.
            if i.mnemonic == "mov" and ops[0].type == x86.X86_OP_MEM and ops[0].mem.base == x86.X86_REG_RSP \
                    and ops[1].type == x86.X86_OP_REG and ops[0].size == 8:
                continue
            if i.mnemonic == "mov" and ops[1].type == x86.X86_OP_MEM and ops[1].mem.base == x86.X86_REG_RSP \
                    and ops[0].type == x86.X86_OP_REG and ops[0].size == 8:
                dest.discard(_full(i, ops[0].reg))
                regs.pop(_full(i, ops[0].reg), None)
                continue
            if i.mnemonic == "mov" and ops[0].type == ops[1].type == x86.X86_OP_REG and ops[0].size == 8 \
                    and holds_dest(i, ops[1].reg) and _full(i, ops[0].reg) not in VOLATILE:
                dest.add(_full(i, ops[0].reg))
                continue
            if i.mnemonic == "mov" and ops[0].type == x86.X86_OP_REG and ops[0].reg == x86.X86_REG_RCX \
                    and ops[1].type == x86.X86_OP_REG and holds_dest(i, ops[1].reg):
                rcx_off = 0
                continue
            if i.mnemonic == "lea" and ops[0].type == x86.X86_OP_REG and ops[0].reg == x86.X86_REG_RCX \
                    and holds_dest(i, ops[1].mem.base) and ops[1].mem.index == 0:
                rcx_off = ops[1].mem.disp
                continue
            if i.mnemonic == "call" and ops[0].type == x86.X86_OP_IMM and rcx_off is not None:
                calls[rcx_off] = ops[0].imm
                rcx_off = None
                dest -= VOLATILE
                regs = {r: v for r, v in regs.items() if r not in VOLATILE}
                continue
        if i.mnemonic in ("xor", "xorps", "pxor") and ops[0].type == ops[1].type == x86.X86_OP_REG \
                and ops[0].reg == ops[1].reg:
            regs[_full(i, ops[0].reg)] = 0
            dest.discard(_full(i, ops[0].reg))
            continue
        if copies is not None and i.mnemonic in STORES and ops[0].type == x86.X86_OP_REG \
                and ops[1].type == x86.X86_OP_MEM and ops[1].mem.base == x86.X86_REG_RIP:
            regs[_full(i, ops[0].reg)] = ("global", i.address + i.size + ops[1].mem.disp)
            dest.discard(_full(i, ops[0].reg))
            continue
        if i.mnemonic == "mov" and ops[0].type == x86.X86_OP_REG and ops[1].type == x86.X86_OP_IMM:
            regs[_full(i, ops[0].reg)] = ops[1].imm & ((1 << (8 * ops[0].size)) - 1)
            dest.discard(_full(i, ops[0].reg))
            continue
        if i.mnemonic in STORES and ops[0].type == x86.X86_OP_MEM and holds_dest(i, ops[0].mem.base) \
                and ops[0].mem.index == 0 and ops[0].mem.segment == 0:
            size, src = ops[0].size, ops[1]
            if src.type == x86.X86_OP_IMM:
                value = src.imm
            elif src.type == x86.X86_OP_REG and _full(i, src.reg) in regs:
                value = regs[_full(i, src.reg)]
            else:
                return None
            if isinstance(value, tuple):          # loaded from a global: only with copies
                copies[ops[0].mem.disp] = (size, value[1])
                continue
            stores[ops[0].mem.disp] = (size, value & ((1 << (8 * size)) - 1))
            continue
        return None
    return None


def _full(i, reg: int) -> str:
    """A register's 64-bit name (eax -> rax, r8d -> r8); xmm registers as themselves."""
    name = i.reg_name(reg)
    if name.startswith("xmm"):
        return name
    table = {"eax": "rax", "ebx": "rbx", "ecx": "rcx", "edx": "rdx", "esi": "rsi", "edi": "rdi",
             "ebp": "rbp", "esp": "rsp", "ax": "rax", "al": "rax", "bx": "rbx", "bl": "rbx",
             "cx": "rcx", "cl": "rcx", "dx": "rdx", "dl": "rdx", "si": "rsi", "sil": "rsi",
             "di": "rdi", "dil": "rdi"}
    if name in table:
        return table[name]
    for suffix in ("d", "w", "b"):
        if name.startswith("r") and name.endswith(suffix) and name[1:-1].isdigit():
            return name[:-1]
    return name


def byte_map(stores: dict[int, tuple[int, int]]) -> dict[int, int]:
    """Offset -> the byte the constructor writes there."""
    out = {}
    for off, (size, value) in stores.items():
        for k in range(size):
            out[off + k] = (value >> (8 * k)) & 0xFF
    return out
