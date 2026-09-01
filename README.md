# crashtriage

Turning SA-MP 0.3.7 crash reports from other people's machines back into readable code.

When someone running the mods crashes, all you get is a wall of hex from a machine you
have never seen. Every address in it is meaningless on its own, because Windows loads
every DLL somewhere different each boot. This repo holds the tool that recovers the
meaning, the findings from each report worked so far, and the reference facts worth not
re-deriving.

## Quickstart

```bash
python3 tools/crashmatch.py parse reports/2026-08-31-wolly-startup/report.txt
```

`parse` needs nothing but the report. It decodes the registers, rebuilds the call stack,
clusters the addresses into probable modules, and pulls any strings out of the stack dump
(file paths often land there and identify the machine).

```bash
python3 tools/crashmatch.py identify reports/2026-08-31-wolly-startup/report.txt \
    --binaries ~/Downloads/their-asi-files
```

`identify` is the one that matters. Give it the reporter's own DLL and ASI files and it
names the faulting module and the exact offset inside it:

```
MATCH: modloader.asi loaded at 0x69CC0000
  fault  = modloader.asi+0xA34E
```

```bash
python3 tools/crashmatch.py disasm their/modloader.asi 0xA34E
```

`disasm` prints annotated disassembly around the fault, marking the faulting
instruction and resolving string constants, imports and MSVC RTTI class names.
Needs `objdump`.

## The one thing to get right

**Ask for the reporter's own binaries.** Not the same version you run, not the version
from the download page: theirs. The first pass on the modloader crash searched every
binary on this machine and matched nothing, because the reporter had a different build
(700,928 bytes vs 672,768). The moment his actual file arrived it matched on the first
try. Byte matching cannot bridge a version difference, and a near-miss looks exactly
like a total miss.

Practically, ask for a zip of every loose `.asi` and `.dll` in the GTA folder, plus
`moonloader/lib/*.dll` and `SAMPFUNCS/*.sf`. Also worth asking up front: the versions of
`modloader.asi` and `d3d9.dll`, since outdated copies of those two account for every
crash traced so far.

## Layout

```
tools/crashmatch.py       parse / identify / disasm
docs/METHOD.md            how the fingerprinting works and why it is trustworthy
docs/KNOWN-CRASHES.md     catalogue of identified signatures - check here first
docs/SAMP-INTERNALS.md    reference facts about samp.dll, thread stacks, modloader
reports/<date>-<who>/     report.txt (raw, as received) + FINDINGS.md
```

## Adding a report

1. `mkdir reports/YYYY-MM-DD-name`, save the raw text verbatim as `report.txt`.
   Paste it whole, including the `State Information` block. Do not tidy it: a dropped
   line loses a stack slot, and one line was already lost that way.
2. Check `docs/KNOWN-CRASHES.md` before doing any work. A repeat signature is a
   two-minute answer instead of an hour.
3. Run `parse`, then `identify` once their binaries arrive.
4. Write `FINDINGS.md` next to the report. If it resolves to a new signature, add it to
   the catalogue.

Reporter binaries are deliberately **not** committed - see `.gitignore`. They are large,
not ours to redistribute, and only needed while a report is being worked.
