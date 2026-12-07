"""Engine and game shares of the denominator (analysis/module-split.json).

Each primary .pdata function of the main .text (the progress denominator) is put in one of four
groups:

  engine       code of a module the local UE4.20 tree has (Engine/Source or Engine/Plugins):
               runtime modules and engine plugins, GameplayAbilities included;
  game         code of a module it does not have: FortniteGame, FortniteUI and the game's own
               plugins (McpProfileSys, CommonUI, SocialDefaults, ...);
  third-party  the prebuilt libraries linked after every module (PhysX, ICU, FreeType, libcurl,
               OpenSSL, WebRTC, OpenEXR, the CRT, ...);
  eh-tail      the unwind funclets and exit-time destructors that follow them.

A placed manifest entry (exact, relocation-equivalent or partial) is classed by the module it was
compiled from. Every other function takes the class of the region it lies in. A monolithic link
keeps each module's objects together, in the same module order in the initializer, code and
destructor groups, so the nearest classified anchors below and above a function tell its module:
UHT-generated functions (their package), direct and virtual natives (their class's package), and
placed engine-source functions (weighted lower: an inline or template copy lands with the first
object that uses it, which may be another module's). A weighted majority over 21 neighbouring
anchors smooths such copies out. Functions whose two neighbouring anchors disagree are counted
apart as boundary functions.

The library and tail regions come from the image: the libraries start after the last generated or
native anchor of the module code, and the tail at the first function of the dense run of unwind
funclets (`push rbp; sub rsp, n; mov rbp, rdx`), which the linker groups after all code.

    python tools/analysis/module_split.py [--quiet]
"""
from __future__ import annotations

import bisect
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "matching"))
from compare import load_decrypted  # noqa: E402
from manifest_io import expand  # noqa: E402
from pe import PEImage  # noqa: E402
from unwind import UNW_FLAG_CHAININFO, parse_unwind  # noqa: E402

OUT = ROOT / "analysis" / "module-split.json"
PLACED = ("exact", "relocation-equivalent", "partial")
WINDOW = 10                       # anchors on each side in the majority
DENSITY_SPAN, SPARSE = 2000, 10   # library region: at most SPARSE anchors per DENSITY_SPAN functions
FUNCLET = re.compile(rb"(?:\x40)?\x55\x48\x83\xec.\x48\x8b\xea", re.S)


def engine_modules() -> set[str]:
    names = set()
    for root in (ROOT / "Engine" / "Source", ROOT / "Engine" / "Plugins"):
        for b in root.rglob("*.[Bb]uild.cs"):
            names.add(b.name[:-len(".build.cs")])
    return names


def main() -> int:
    quiet = "--quiet" in sys.argv
    img = PEImage()
    dimg = load_decrypted(img)
    if dimg is None:
        print("needs the validated decrypted image (tools/matching/ingest_dump.py)", file=sys.stderr)
        return 1
    text = img.sections[0]
    primary = sorted(rf.begin for rf in img.runtime_functions() if text.contains_rva(rf.begin)
                     and not parse_unwind(img, rf.unwind).flags & UNW_FLAG_CHAININFO)
    pset = set(primary)
    engine = engine_modules()

    entries = []
    cls_pkg: dict[str, str] = {}
    for f in sorted((ROOT / "analysis").glob("functions*.json")):
        base = f.stem
        for e in expand(json.loads(f.read_text(encoding="utf-8"))):
            entries.append((base, e))
            if base.startswith("functions-uht-"):
                p = e.get("package") or (e.get("unit") or "").split(".")[0]
                if p and e.get("class"):
                    cls_pkg.setdefault(e["class"], p)

    source: dict[int, bool] = {}            # placed entry -> engine?
    anchors: Counter = Counter()            # rva -> signed weight (+ engine, - game)
    strong: list[int] = []                  # generated and native anchors
    state: dict[int, str] = {}
    for base, e in entries:
        r = e.get("start_rva")
        if not isinstance(r, str):
            continue
        r = int(r, 16)
        if e.get("in_denominator"):
            state[r] = e.get("match")
        if e.get("match") not in PLACED:
            continue
        if base.startswith("functions-engine-"):
            source[r] = True
            anchors[r] += 1
        elif base.startswith("functions-uht-"):
            p = e.get("package") or (e.get("unit") or "").split(".")[0]
            if p:
                source[r] = p in engine
                anchors[r] += 3 if source[r] else -3
                strong.append(r)
        elif e.get("class") in cls_pkg:
            source[r] = cls_pkg[e["class"]] in engine
            anchors[r] += 3 if source[r] else -3
    ni = json.loads((ROOT / "analysis" / "native-implementations.json").read_text(encoding="utf-8"))
    vt = json.loads((ROOT / "analysis" / "vtables.json").read_text(encoding="utf-8"))
    for rec in ni["natives"] + vt["implementations"]:
        if "rva" in rec and rec.get("class") in cls_pkg and rec.get("confidence", "").startswith("high"):
            r = int(rec["rva"], 16)
            anchors[r] += 2 if cls_pkg[rec["class"]] in engine else -2
            strong.append(r)

    # the tail: the dense run of unwind funclets
    funclets = [r for r in primary if FUNCLET.match(dimg.read(r, 10))]
    runs, start = [], 0
    for i in range(1, len(funclets) + 1):
        if i == len(funclets) or funclets[i] - funclets[i - 1] > 0x4000:
            runs.append((i - start, funclets[start]))
            start = i
    tail_start = max(runs)[1]
    # the libraries: after the last anchor followed by module code. Below the tail, folded copies
    # (an ICF-folded trivial virtual, a body identical to a library's) still place a few anchors
    # among the libraries, so the region starts after the last anchor from which every later one
    # has at most SPARSE others in the next DENSITY_SPAN functions.
    below = sorted(r for r in anchors if r < tail_start)
    pos = {r: bisect.bisect_left(primary, r) for r in below}
    dense = [r for k, r in enumerate(below)
             if bisect.bisect_right(below, primary[min(pos[r] + DENSITY_SPAN, len(primary) - 1)]) - k - 1 > SPARSE]
    lib_start = primary[bisect.bisect_right(primary, dense[-1])]

    xs = sorted(r for r, w in anchors.items() if w and r < lib_start)
    ws = [anchors[r] for r in xs]
    smooth = []
    for i in range(len(xs)):
        s = sum(ws[max(0, i - WINDOW):i + WINDOW + 1])
        smooth.append(s > 0 if s else ws[i] > 0)

    groups = {g: Counter() for g in ("engine", "game", "third-party", "eh-tail")}
    boundary = Counter()
    for r in primary:
        if r in source:
            g = "engine" if source[r] else "game"
        elif r >= tail_start:
            g = "eh-tail"
        elif r >= lib_start:
            g = "third-party"
        else:
            i = bisect.bisect_left(xs, r)
            lo, hi = max(i - 1, 0), min(i, len(xs) - 1)
            if smooth[lo] == smooth[hi]:
                eng = smooth[lo]
            else:
                eng = smooth[lo] if r - xs[lo] <= xs[hi] - r else smooth[hi]
                boundary["engine" if eng else "game"] += 1
            g = "engine" if eng else "game"
        groups[g]["functions"] += 1
        groups[g][state.get(r) or "unplaced"] += 1

    def row(c: Counter) -> dict:
        return {"functions": c["functions"], "exact": c["exact"],
                "relocation-equivalent": c["relocation-equivalent"], "partial": c["partial"],
                "unplaced": c["unplaced"]}

    out = {
        "schema_version": 1,
        "generated_by": "tools/analysis/module_split.py",
        "reference_sha256": img.sha256(),
        "denominator": len(primary),
        "definition": ("Primary .pdata functions of the main .text, by module: engine (a module of the "
                       "local UE4.20 tree), game (any other module), third-party (prebuilt libraries "
                       "linked after the modules), eh-tail (unwind funclets and exit-time destructors). "
                       "Placed functions by the module they were compiled from; the rest by the "
                       "linker region they lie in (see the tool's docstring)."),
        "regions": {"third_party_start": f"0x{lib_start:08X}", "eh_tail_start": f"0x{tail_start:08X}"},
        "groups": {g: row(c) for g, c in groups.items()},
        "boundary_functions": {"classed_engine": boundary["engine"], "classed_game": boundary["game"]},
    }
    OUT.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
    if not quiet:
        for g, c in groups.items():
            print(f"{g:12s} {c['exact']:6d} exact of {c['functions']:6d} "
                  f"({100 * c['exact'] / max(c['functions'], 1):.2f} %)")
        print(f"regions: third-party from 0x{lib_start:08X}, tail from 0x{tail_start:08X}; "
              f"boundary functions: {boundary['engine']} classed engine, {boundary['game']} game")
    return 0


if __name__ == "__main__":
    sys.exit(main())
