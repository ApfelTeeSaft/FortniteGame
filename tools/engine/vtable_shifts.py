"""Where our engine vtables' slots stop lining up with the reference's (diagnostics only).

For every reflected class of analysis/vtables.json whose primary vtable one of our compiled
engine objects defines (??_7<Class>@@6B@, or the first base's ??_7<Class>@@6B<Base>@@@), each
slot's function is looked up in the manifests: a placed entry (exact, relocation-equivalent or
partial) gives its reference address. When that address is the reference vtable's slot k+d
rather than k, the slot has moved by d. A run of equal slots followed by d = -1 means one virtual
our class declares between them is absent from the reference (or the reverse for +1); a
+1/-1 pair, two declared in another order. Only placed slots are evidence, so a shift whose
later slots are all unplaced is not seen; --nearmiss adds the best same-length reference function
of each unplaced slot from a near-miss survey (a JSON list of {"name", "ref"} records, as
nearmiss.py's survey finds them), which is weaker evidence.

A placement is only as good as the manifest name behind it. Bodies that differ only in the
virtual they call on another class (APawn's AddControllerPitchInput, ...YawInput and
...RollInput each call one of APlayerController's three) are told apart by that class's slots:
while its vtable is shifted, they are matched under each other's names, and this class then
appears shifted too. Model the callee class's shift first and re-check on freshly compared
manifests before reading such a class's deltas.

Each class with a shift is printed with its delta counts and every point where the delta
changes, between the last slot with the old delta and the first with the new one. Nothing is
written to the manifests.

    python tools/engine/vtable_shifts.py [--class APlayerController] [--nearmiss nm.json]
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "matching"))
import build as B  # noqa: E402
import ue_target as T  # noqa: E402
from coff import CoffObject  # noqa: E402
from manifest_io import expand  # noqa: E402

PLACED = ("exact", "relocation-equivalent", "partial")
DELTAS = (0, -1, 1, -2, 2, -3, 3)


def our_vtables(classes: set[str]) -> dict[str, tuple[str, list[str]]]:
    """class -> (object, slot symbols) of the first object that defines its primary vtable."""
    out: dict[str, tuple[str, list[str]]] = {}
    for record in sorted(T.BUILD_DIR.glob("*.build.json")):
        for unit in json.loads(record.read_text(encoding="utf-8"))["units"]:
            if not unit["ok"]:
                continue
            obj = CoffObject(B.OBJ_ROOT / unit["object"])
            for sym in obj.symbols:
                if sym is None or sym.section <= 0 or not sym.name.startswith("??_7"):
                    continue
                name = sym.name[4:].split("@@")[0]
                if name not in classes or name in out:
                    continue
                suffix = sym.name[4 + len(name) + 2:]
                if suffix != "6B@" and not suffix.startswith(("6BU", "6BA")):
                    continue        # an interface's or another secondary vtable
                relocs = {r.offset: r.symbol for r in obj.sections[sym.section - 1].relocs}
                slots, k = [], 0
                while sym.value + 8 * k in relocs:
                    slots.append(relocs[sym.value + 8 * k])
                    k += 1
                out[name] = (unit["object"], slots)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--class", dest="cls", help="only this class, every slot listed")
    ap.add_argument("--nearmiss", type=Path, help="near-miss survey JSON: unplaced slots' best reference function")
    ap.add_argument("--manifests", type=Path, help="directory of the functions*.json to read (default analysis/; "
                    "e.g. a committed copy while map.py's proposals await compare.py)")
    a = ap.parse_args()
    from compare import load_decrypted
    from pe import PEImage
    img = PEImage()
    image = load_decrypted(img)
    if image is None:
        print("needs the validated decrypted image (tools/matching/ingest_dump.py)", file=sys.stderr)
        return 1
    root = Path(__file__).resolve().parents[2]
    vt = json.loads((root / "analysis" / "vtables.json").read_text(encoding="utf-8"))
    classes = {c["class"]: c for c in vt["classes"] if c.get("vtable")}
    if a.cls:
        classes = {a.cls: classes[a.cls]}
    placed: dict[str, int] = {}
    named: dict[int, str] = {}
    for path in sorted((a.manifests or root / "analysis").glob("functions*.json")):
        for e in expand(json.loads(path.read_text(encoding="utf-8"))):
            if e.get("symbol") and e.get("match") in PLACED:
                placed[e["symbol"]] = int(e["start_rva"], 16)
                named.setdefault(int(e["start_rva"], 16), e["symbol"])
    near = {}
    if a.nearmiss:
        near = {x["name"]: x["ref"] for x in json.loads(a.nearmiss.read_text(encoding="utf-8"))}
    ours = our_vtables(set(classes))
    shifted = 0
    for name, (objpath, slots) in sorted(ours.items()):
        c = classes[name]
        start = int(c["vtable"], 16)
        count = max(c.get("slots_upper") or 0, c.get("slots_lower") or 0, len(slots)) + 4
        ref = [struct.unpack("<Q", image.read(start + 8 * k, 8))[0] - img.image_base for k in range(count)]
        tags: list = []
        for k, sym in enumerate(slots):
            at = placed.get(sym, near.get(sym))
            if at is None:
                tags.append(None)
                continue
            hit = [d for d in DELTAS if 0 <= k + d < len(ref) and ref[k + d] == at]
            tags.append(hit[0] if hit else "?")
        deltas = Counter(t for t in tags if isinstance(t, int))
        if a.cls:
            for k, sym in enumerate(slots):
                print(f"{k:4d} {8 * k:#6x} {str(tags[k]):>4s} ref {ref[k]:#010x} "
                      f"{named.get(ref[k], '')[:60]:60s} ours {sym[:80]}")
            continue
        if not deltas or set(deltas) == {0}:
            continue
        shifted += 1
        print(f"{name}: ours {len(slots)} slots, the reference's {c.get('slots_lower')}..{c.get('slots_upper')}; "
              f"slot deltas {dict(deltas)} [{objpath}]")
        previous, at = 0, -1
        for k, t in enumerate(tags):
            if isinstance(t, int):
                if t != previous:
                    print(f"    {previous:+d} -> {t:+d} between slot {at} ({slots[at] if at >= 0 else '-'}) "
                          f"and slot {k} ({slots[k]})")
                previous, at = t, k
    if not a.cls:
        print(f"{len(ours)} classes compared, {shifted} with shifted slots")
    return 0


if __name__ == "__main__":
    sys.exit(main())
