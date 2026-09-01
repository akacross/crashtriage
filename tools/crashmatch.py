#!/usr/bin/env python3
"""
crashmatch - identify the faulting module in a SA-MP 0.3.7 crash report.

A SA-MP crash report gives raw addresses from someone else's machine. Windows
loads every DLL at a different address each boot (ASLR), so those addresses mean
nothing on their own. This tool recovers the meaning:

  1. parse the report (fault address, registers, stack dump)
  2. rebuild the EBP chain to get real return addresses
  3. brute-force every 64KB-aligned load base against candidate binaries,
     keeping only bases where every return address sits exactly one instruction
     after a real `call`, and each call's target is the function containing the
     next return address down

A wrong base fails almost immediately; the right one lines up perfectly.
Measured false-positive rate is ~7-9% per address, so a full chain match on 4
return addresses is roughly 1 in 15,000.

Usage:
    crashmatch.py parse    <report.txt>
    crashmatch.py identify <report.txt> --binaries DIR_OR_FILE [...]
    crashmatch.py disasm   <binary> <rva-or-va> [--count N] [--base HEX]

Requires objdump (binutils) for the `disasm` subcommand only.
"""

import argparse
import glob
import os
import re
import struct
import subprocess
import sys

# --------------------------------------------------------------------------
# PE
# --------------------------------------------------------------------------


class PE:
    """Minimal 32-bit PE reader: sections, RVA->file offset, imports, RTTI."""

    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        d = self.data
        if d[:2] != b"MZ":
            raise ValueError("not a PE file")
        e_lfanew = struct.unpack_from("<I", d, 0x3C)[0]
        if d[e_lfanew:e_lfanew + 4] != b"PE\0\0":
            raise ValueError("not a PE file")
        coff = e_lfanew + 4
        self.nsec = struct.unpack_from("<H", d, coff + 2)[0]
        size_opt = struct.unpack_from("<H", d, coff + 16)[0]
        opt = coff + 20
        self.magic = struct.unpack_from("<H", d, opt)[0]
        if self.magic != 0x10B:
            raise ValueError("not a 32-bit PE")
        self.imagebase = struct.unpack_from("<I", d, opt + 28)[0]
        self.sizeofimage = struct.unpack_from("<I", d, opt + 56)[0]
        self.dllchar = struct.unpack_from("<H", d, opt + 70)[0]
        sec = opt + size_opt
        self.sections = []
        for i in range(self.nsec):
            o = sec + i * 40
            name = d[o:o + 8].rstrip(b"\0").decode("latin1")
            vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", d, o + 8)
            chars = struct.unpack_from("<I", d, o + 36)[0]
            self.sections.append(
                dict(name=name, vaddr=vaddr, vsize=vsize,
                     raddr=raddr, rsize=rsize, chars=chars))

    @property
    def aslr(self):
        return bool(self.dllchar & 0x40)

    @property
    def packed(self):
        """Section names that betray a packer - byte matching cannot work."""
        marks = (".vmp", ".themida", "upx", ".enigma", ".aspack", ".petite")
        return [s["name"] for s in self.sections
                if any(m in s["name"].lower() for m in marks)]

    def section_of(self, rva):
        for s in self.sections:
            if s["vaddr"] <= rva < s["vaddr"] + max(s["vsize"], s["rsize"]):
                return s
        return None

    def is_exec(self, rva):
        s = self.section_of(rva)
        return bool(s and s["chars"] & 0x20000000)

    def is_data(self, rva):
        s = self.section_of(rva)
        return bool(s and not s["chars"] & 0x20000000)

    def in_image(self, rva):
        return 0 <= rva < self.sizeofimage

    def read(self, rva, n):
        """Bytes at rva, or None if unmapped or not backed by file data."""
        s = self.section_of(rva)
        if not s:
            return None
        off = rva - s["vaddr"]
        if off < 0 or off + n > s["rsize"]:
            return None
        return self.data[s["raddr"] + off:s["raddr"] + off + n]

    def cstring(self, rva, limit=200):
        b = self.read(rva, limit)
        if not b:
            return None
        end = b.find(b"\0")
        if end < 0:
            return None
        s = b[:end]
        if len(s) >= 4 and all(32 <= c < 127 for c in s):
            return s.decode("latin1")
        return None

    def rtti_name(self, vtable_va):
        """MSVC: vtable-4 -> complete object locator -> type descriptor name."""
        vt = vtable_va - self.imagebase
        b = self.read(vt - 4, 4)
        if not b:
            return None
        col = struct.unpack("<I", b)[0]
        b = self.read(col - self.imagebase, 20)
        if not b:
            return None
        ptd = struct.unpack_from("<I", b, 12)[0]
        return self.cstring(ptd - self.imagebase + 8)

    def imports(self):
        """{iat_rva: (dll, symbol)}"""
        d = self.data
        e_lfanew = struct.unpack_from("<I", d, 0x3C)[0]
        opt = e_lfanew + 4 + 20
        imp_rva = struct.unpack_from("<I", d, opt + 104)[0]
        out = {}
        if not imp_rva:
            return out
        i = 0
        while True:
            ent = self.read(imp_rva + i * 20, 20)
            if not ent:
                break
            oft, _ts, _fc, name_rva, fta = struct.unpack("<IIIII", ent)
            if oft == 0 and fta == 0:
                break
            dll = self.cstring(name_rva) or "?"
            thunk = oft or fta
            j = 0
            while True:
                t = self.read(thunk + j * 4, 4)
                if not t:
                    break
                v = struct.unpack("<I", t)[0]
                if v == 0:
                    break
                sym = f"#{v & 0xFFFF}" if v & 0x80000000 else self.cstring(v + 2)
                out[fta + j * 4] = (dll, sym or "?")
                j += 1
            i += 1
        return out


# --------------------------------------------------------------------------
# x86 call recognition
# --------------------------------------------------------------------------

def call_ending_at(pe, ret_rva):
    """Is there a call instruction ending exactly at ret_rva?

    Returns ('E8', target_rva) for a direct call, ('IND', None) for a call
    through register/memory, or None.
    """
    b = pe.read(ret_rva - 8, 8)
    if not b or len(b) < 8:
        return None
    if b[3] == 0xE8:                       # E8 rel32, 5 bytes
        return ("E8", ret_rva + struct.unpack_from("<i", b, 4)[0])
    for length in (2, 3, 4, 5, 6, 7):      # FF /2, call r/m32
        i = 8 - length
        if b[i] == 0xFF and ((b[i + 1] >> 3) & 7) == 2:
            return ("IND", None)
    if b[1] == 0x9A:                       # far call, 7 bytes
        return ("9A", None)
    return None


_PROLOGUES = (
    b"\x8b\xff\x55\x8b\xec", b"\x55\x8b\xec", b"\x55\x8d\x6c\x24",
    b"\x83\xec", b"\x81\xec", b"\x8b\x44\x24", b"\x8b\x4c\x24",
    b"\x53", b"\x56", b"\x57", b"\x55", b"\x51", b"\x50", b"\x6a", b"\xb8",
)


def looks_like_entry(pe, rva):
    """Function entry: preceded by int3/nop padding, or a known prologue."""
    b = pe.read(rva - 1, 8)
    if not b:
        return False
    if b[0] in (0xCC, 0x90):
        return True
    return any(b[1:].startswith(p) for p in _PROLOGUES)


# --------------------------------------------------------------------------
# crash report parsing
# --------------------------------------------------------------------------

REG_NAMES = ("EAX", "EBX", "ECX", "EDX", "ESI", "EDI", "EBP", "ESP", "EFLAGS")


class Report:
    def __init__(self, text):
        self.text = text
        self.fault = self._hex(r"Exception At Address:\s*0x([0-9A-Fa-f]+)")
        self.base = self._hex(r"\bBase:\s*0x([0-9A-Fa-f]+)")
        self.regs = {}
        for r in REG_NAMES:
            v = self._hex(rf"\b{r}:\s*0x([0-9A-Fa-f]+)")
            if v is not None:
                self.regs[r] = v
        m = re.search(r"SCM Op:\s*0x([0-9A-Fa-f]+)", text)
        self.scm_op = int(m.group(1), 16) if m else None
        m = re.search(r"LastRendObj:\s*(\d+)", text)
        self.last_rend_obj = int(m.group(1)) if m else None
        m = re.search(r"Game Version:\s*(.+)", text)
        self.game_version = m.group(1).strip() if m else None
        self.stack = self._parse_stack()

    def _hex(self, pattern):
        m = re.search(pattern, self.text)
        return int(m.group(1), 16) if m else None

    def _parse_stack(self):
        """{address: dword} from the '+00A0: 0x.. 0x.. 0x.. 0x..' block."""
        esp = self.regs.get("ESP")
        if esp is None:
            return {}
        mem = {}
        for line in self.text.splitlines():
            m = re.match(r"\s*\+([0-9A-Fa-f]{4}):\s*(.*)$", line)
            if not m:
                continue
            off = int(m.group(1), 16)
            words = re.findall(r"0x([0-9A-Fa-f]{8})", m.group(2))
            for i, w in enumerate(words):
                mem[esp + off + i * 4] = int(w, 16)
        return mem

    # -- derived views -----------------------------------------------------

    def ebp_chains(self, min_len=2):
        """All ascending (frame, saved_ebp, ret) chains in the stack dump.

        A function without a `push ebp` prologue is invisible here, so the next
        link up can be a grandparent rather than the direct caller. Multiple
        chains usually means one is live and the rest are stale residue sitting
        inside a large frame's uninitialised locals.
        """
        mem = self.stack
        if not mem:
            return []
        lo, hi = min(mem), max(mem)

        def follow(start):
            out, seen, cur = [], set(), start
            while cur in mem and cur + 4 in mem and cur not in seen:
                seen.add(cur)
                saved, ret = mem[cur], mem[cur + 4]
                if not (lo < saved <= hi + 0x4000 and saved > cur):
                    break
                if ret < 0x10000 or ret == 0xFFFFFFFF:
                    break
                out.append((cur, saved, ret))
                cur = saved
            return out

        chains, covered = [], set()
        for a in sorted(mem):
            if a in covered:
                continue
            c = follow(a)
            if len(c) >= min_len:
                chains.append(c)
                covered.update(f for f, _, _ in c)
        chains.sort(key=lambda c: (-len(c), c[0][0]))
        return chains

    def live_chain(self):
        """Best guess at the live chain.

        Live frames are contiguous upward from ESP, so the innermost live frame
        is the *lowest* genuine frame - not the longest chain, which is often
        stale residue sitting in a large frame's uninitialised locals. If the
        EBP register itself lands on a frame, that is authoritative.
        """
        chains = self.ebp_chains()
        if not chains:
            return []
        ebp = self.regs.get("EBP")
        for c in chains:
            if ebp and c[0][0] == ebp:
                return c
        return min(chains, key=lambda c: (c[0][0], -len(c)))

    @staticmethod
    def _looks_like_text(v):
        """All four bytes printable ASCII - almost certainly string data."""
        return all(32 <= c < 127 for c in struct.pack("<I", v))

    def code_addresses(self):
        """Stack values that look like code pointers, not data or small ints."""
        esp = self.regs.get("ESP", 0)
        stack_lo, stack_hi = esp & ~0xFFFFF, (esp | 0xFFFFF) + 1
        out = set()
        for v in self.stack.values():
            if not (0x00400000 < v < 0x7F000000 and v & 0xFFFF):
                continue
            if self._looks_like_text(v):
                continue
            if stack_lo <= v < stack_hi:      # a pointer into this same stack
                continue
            out.add(v)
        if self.fault:
            out.add(self.fault)
        return sorted(out)

    def module_bands(self, gap=0x800000):
        """Cluster code addresses into probable modules."""
        addrs = [a for a in self.code_addresses() if a > 0x10000000]
        bands, cur = [], []
        for a in addrs:
            if cur and a - cur[-1] > gap:
                bands.append(cur)
                cur = []
            cur.append(a)
        if cur:
            bands.append(cur)
        return bands

    def strings(self, min_len=6):
        """ASCII recovered from the stack dump - paths are the useful ones."""
        mem = self.stack
        out, run, start = [], bytearray(), None
        for a in sorted(mem) + [None]:
            raw = struct.pack("<I", mem[a]) if a is not None else b"\0\0\0\0"
            for i, c in enumerate(raw):
                if 32 <= c < 127:
                    if start is None:
                        start = a + i
                    run.append(c)
                else:
                    if len(run) >= min_len:
                        out.append((start, run.decode("latin1")))
                    run, start = bytearray(), None
        return out

    def aligned_values(self):
        """64KB-aligned stack values - often a module base handed around."""
        return sorted({v for v in self.stack.values()
                       if v and v & 0xFFFF == 0 and 0x00400000 < v < 0x7F000000})


# --------------------------------------------------------------------------
# fingerprinting
# --------------------------------------------------------------------------

class Candidate:
    def __init__(self, path, base, score, detail, extra_hits, chain):
        self.path, self.base = path, base
        self.score, self.detail = score, detail
        self.extra_hits, self.chain = extra_hits, chain

    @property
    def name(self):
        return os.path.basename(self.path)


def fingerprint(pe, fault, rets, extra=(), require_exec=True):
    """Best (base, score) for this binary. score is out of 3*len(rets)."""
    codes = [fault] + list(rets)
    lo, hi = min(codes), max(codes)
    if pe.sizeofimage < hi - lo:
        return None
    best = None
    base = lo & ~0xFFFF
    while base + pe.sizeofimage > hi:
        ok = pe.is_exec(fault - base) if require_exec else pe.in_image(fault - base)
        if ok and all(pe.is_exec(r - base) for r in rets):
            score, detail = 0, ""
            # deeper[i] is the address the call at rets[i] must have led toward
            deeper = [fault] + list(rets[:-1])
            for ret, deep in zip(rets, deeper):
                c = call_ending_at(pe, ret - base)
                if not c:
                    detail += "."
                    continue
                kind, target = c
                if kind != "E8":
                    score += 1
                    detail += "i"
                    continue
                d_rva = deep - base
                if (target is not None and pe.is_exec(target)
                        and target <= d_rva and d_rva - target < 0x8000
                        and looks_like_entry(pe, target)):
                    score += 3
                    detail += "E"
                elif target is not None and pe.is_exec(target):
                    score += 1
                    detail += "e"
                else:
                    detail += "x"
            hits = sum(1 for a in extra
                       if pe.is_exec(a - base) and call_ending_at(pe, a - base))
            if best is None or (score, hits) > (best[1], best[2]):
                best = (base, score, hits, detail)
        base -= 0x10000
    return best


def collect_binaries(paths):
    out = []
    exts = (".dll", ".asi", ".sf", ".exe")
    for p in paths:
        if os.path.isdir(p):
            for ext in exts:
                out += glob.glob(os.path.join(p, "**", "*" + ext), recursive=True)
                out += glob.glob(os.path.join(p, "**", "*" + ext.upper()), recursive=True)
        else:
            out.append(p)
    return sorted(set(out))


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_parse(args):
    rep = Report(open(args.report, encoding="utf-8", errors="replace").read())
    print(f"fault           0x{rep.fault:08X}")
    print(f"samp.dll base   0x{rep.base:08X}   (fault is "
          f"{(rep.fault - rep.base) / 2**30:+.2f} GB from it)")
    print("registers      ", "  ".join(
        f"{k}={v:08X}" for k, v in rep.regs.items() if k != "EFLAGS"))
    if rep.scm_op is not None:
        state = "startup / not in gameplay" if rep.scm_op == 0 else "in gameplay"
        print(f"SCM Op          0x{rep.scm_op:X}  ({state})")
    if rep.last_rend_obj is not None:
        print(f"LastRendObj     {rep.last_rend_obj}"
              f"{'  (was rendering)' if rep.last_rend_obj else ''}")
    esp = rep.regs.get("ESP")
    if esp:
        top = (esp + 0xFFFF) & ~0xFFFF
        print(f"stack           ESP 0x{esp:08X}, ~{top - esp} bytes below "
              f"0x{top:08X} (shallow = early startup or a young thread)")

    print("\nEBP chains (deepest frame first; the first chain is the likely live one)")
    for n, chain in enumerate(rep.ebp_chains()):
        tag = "live?" if n == 0 else "stale?"
        print(f"  [{tag}]")
        for frame, saved, ret in chain:
            print(f"    frame 0x{frame:08X} -> saved 0x{saved:08X}   ret 0x{ret:08X}")

    bands = rep.module_bands()
    if bands:
        print("\nprobable module bands")
        for b in bands:
            span = b[-1] - b[0]
            print(f"  0x{b[0]:08X} .. 0x{b[-1]:08X}   span {span / 2**20:5.2f} MB"
                  f"   {len(b)} addrs")

    aligned = rep.aligned_values()
    if aligned:
        print("\n64KB-aligned stack values (candidate module bases)")
        print("  " + "  ".join(f"0x{a:08X}" for a in aligned))

    strs = rep.strings()
    if strs:
        print("\nstrings on the stack")
        for addr, s in strs:
            print(f"  0x{addr:08X}  {s}")


def cmd_identify(args):
    rep = Report(open(args.report, encoding="utf-8", errors="replace").read())

    # A call chain routinely crosses modules (script engine -> runtime -> game),
    # and a return address in a different DLL can never satisfy the fingerprint.
    # Keep only the addresses plausibly in the same image as the fault.
    band = args.band
    in_band = lambda a: abs(a - rep.fault) < band

    if args.rets:
        trials = [("--rets", [int(x, 16) for x in args.rets])]
    else:
        # Which chain is live can be genuinely ambiguous, so try them all
        # rather than betting the answer on one heuristic.
        live = rep.live_chain()
        trials = []
        for c in rep.ebp_chains():
            rets = [ret for _, _, ret in c if in_band(ret)]
            if not rets:
                continue        # chain returns into some other module entirely
            label = f"frame 0x{c[0][0]:08X}" + (" (live?)" if c is live else "")
            dropped = len(c) - len(rets)
            if dropped:
                label += f" [{dropped} out-of-band ret(s) dropped]"
            trials.append((label, rets))
        # Deduplicate: filtering often collapses several chains to the same set.
        seen, uniq = set(), []
        for label, rets in trials:
            key = tuple(rets)
            if key not in seen:
                seen.add(key)
                uniq.append((label, rets))
        trials = uniq
    if not trials:
        sys.exit("no usable return addresses recovered; pass them with --rets")

    binaries = collect_binaries(args.binaries)
    print(f"fault 0x{rep.fault:08X}   searching {len(binaries)} binaries "
          f"against {len(trials)} candidate chain(s)\n")

    loaded, skipped = [], []
    for path in binaries:
        try:
            pe = PE(path)
        except Exception:
            continue
        if pe.packed:
            skipped.append((path, "packed: " + ",".join(pe.packed)))
            continue
        loaded.append((path, pe))

    overall = None
    for label, rets in trials:
        extra = [a for a in rep.code_addresses()
                 if a not in rets and a != rep.fault and in_band(a)]
        results = []
        for path, pe in loaded:
            best = fingerprint(pe, rep.fault, rets, extra)
            if best:
                base, score, hits, detail = best
                results.append(Candidate(path, base, score, detail, hits, rets))
        results.sort(key=lambda c: (-c.score, -c.extra_hits, c.name))
        maxscore = 3 * len(rets)
        print(f"chain {label}: " + " ".join(f"0x{r:08X}" for r in rets))
        if not results:
            print("    (no binary large enough for this chain's span)\n")
            continue
        for c in results[:5]:
            print(f"    {c.name:<28} base 0x{c.base:08X} "
                  f"{c.score:>3}/{maxscore:<3} other {c.extra_hits:>3}/{len(extra):<3}"
                  f"  {c.detail}")
        top = results[0]
        runner = results[1].score if len(results) > 1 else 0
        # confident = most of the chain verified AND clear of the runner-up
        if top.score >= 2 * len(rets) and top.score >= runner + 3:
            if overall is None or top.score > overall[0].score:
                overall = (top, rets)
        print()

    for path, why in skipped:
        print(f"    {os.path.basename(path):<28} skipped ({why})")

    if not overall:
        print("\nNO CONFIDENT MATCH - every score is within noise (~7-9% of "
              "addresses look call-preceded by chance).")
        print("The faulting binary is not in the set searched. Ask the reporter "
              "for their own copies; a different build of the same DLL will not match.")
        return

    top, rets = overall
    print(f"\nMATCH: {top.name} loaded at 0x{top.base:08X}")
    print(f"  fault  = {top.name}+0x{rep.fault - top.base:X}")
    for r in rets:
        print(f"  return = {top.name}+0x{r - top.base:X}")
    print(f"\n  disassemble it:\n    crashmatch.py disasm "
          f"{top.path} 0x{rep.fault - top.base:X}")


def cmd_disasm(args):
    pe = PE(args.binary)
    val = int(args.address, 16)
    base = int(args.base, 16) if args.base else None
    rva = val - base if base else (val - pe.imagebase if val >= pe.imagebase else val)
    va = pe.imagebase + rva
    start = va - args.back
    stop = va + args.count
    out = subprocess.run(
        ["objdump", "-d", "-M", "intel",
         f"--start-address={hex(start)}", f"--stop-address={hex(stop)}",
         args.binary],
        capture_output=True, text=True).stdout
    iat = pe.imports()
    for line in out.splitlines():
        notes = []
        for h in re.findall(r"0x([0-9a-fA-F]{6,8})", line):
            v = int(h, 16)
            s = pe.cstring(v - pe.imagebase)
            if s:
                notes.append(f'"{s}"')
            imp = iat.get(v - pe.imagebase)
            if imp:
                notes.append(f"{imp[0]}!{imp[1]}")
            rt = pe.rtti_name(v)
            if rt:
                notes.append(f"vtable of {rt}")
        marker = "  <== FAULT" if line.strip().startswith(f"{va:x}:") else ""
        print(line + ("   ; " + " ".join(notes) if notes else "") + marker)


def _num(s):
    """Accept 0x-prefixed hex or plain decimal."""
    return int(s, 16) if s.lower().startswith("0x") else int(s)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="decode a crash report without any binaries")
    p.add_argument("report")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("identify", help="find which binary the fault is in")
    p.add_argument("report")
    p.add_argument("--binaries", nargs="+", required=True,
                   help="directories or files to search")
    p.add_argument("--rets", nargs="*",
                   help="override return addresses (hex) if the chain is wrong")
    p.add_argument("--band", type=_num, default=0x1000000,
                   help="max distance from the fault for an address to count as "
                        "same-module (default 16MB)")
    p.set_defaults(func=cmd_identify)

    p = sub.add_parser("disasm", help="disassemble a matched binary, annotated")
    p.add_argument("binary")
    p.add_argument("address", help="RVA, VA, or crash address with --base")
    p.add_argument("--base", help="runtime load base, if address is from a crash log")
    p.add_argument("--count", type=_num, default=0x80)
    p.add_argument("--back", type=_num, default=0x20)
    p.set_defaults(func=cmd_disasm)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
