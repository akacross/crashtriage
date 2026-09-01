# Method

How a SA-MP crash report becomes a named function, and why the answer can be trusted.

## What the report actually gives you

```
SA-MP 0.3.7
Exception At Address: 0x69CCA34E
Base: 0x041C0000
```

`Base` is **samp.dll's load base**, not the game's. That is the first useful fact:
`gta_sa.exe` is always at `0x00400000` (it has no DYNAMICBASE flag, so it never moves),
so an address far from both `0x00400000` and the `Base` value is in some third-party DLL.
In the modloader crash the fault was 1.59 GB past samp.dll, which ruled out SA-MP
immediately.

The stack dump is the real payload. Everything else follows from it.

## Rebuilding the call stack

Walk the dump looking for ascending `(saved_ebp, return_address)` pairs. Start at the EBP
register if it points into the dump; that link is authoritative. A chain of three or more
ascending links is real - the odds of hitting one by chance are negligible.

Two things routinely go wrong here:

**Functions without frame pointers are invisible.** If a function does not `push ebp`, it
never appears in the chain, so the next link up can be a grandparent rather than the
direct caller. In the modloader crash the function at `1000A430` is exactly this, which is
why the chain skips straight from the faulting function to its grandparent.

**Several chains usually exist, and only one is live.** Live frames are contiguous upward
from ESP. A large frame's uninitialised locals hold residue from earlier, deeper calls,
and that residue often forms a perfectly valid-looking chain. The live one is the chain
starting at the *lowest* frame address, not the longest one - `crashmatch` originally got
the render report wrong by preferring length, and picked a stale ntdll chain over the real
one. When it is ambiguous, `identify` now tries every chain and keeps whichever produces
a match, so a wrong guess cannot lose the answer.

## Fingerprinting the module

Every genuine return address has one property that survives ASLR: **there is a `call`
instruction ending exactly at it.** That is enough to find the load base.

For each candidate binary, for every 64KB-aligned base where the addresses would fit
inside the image:

1. the fault address must land in an executable section
2. every return address must land in an executable section
3. every return address must have a `call` ending exactly at it - `E8 rel32`, or the
   `FF /2` register/memory forms, checked at each possible instruction length

Then the check that makes it conclusive: for a direct `E8` call, resolve the target.
**The call at return address N must land on the entry of the function containing return
address N-1.** A coincidental byte pattern will not also point at the right function.

Scoring is 3 points for a verified target, 1 for an indirect call or an unverifiable
target, 0 for no call at all.

## Why this is not guesswork

The per-address false-positive rate was measured, not assumed: 20,000 random executable
addresses were tested in MoonLoader.asi, SAMPFUNCS.asi and samp.dll. Between 5.1% and
9.0% of random addresses look call-preceded. So four independent return addresses matching
by chance is roughly **1 in 15,000**, before the call-target check tightens it further.

In practice the separation is stark. On the modloader crash the correct binary scored
10/12 and the next best scored 3/12 - and the 3/12 entries were different modules at
different bases each time, i.e. noise. A real match also cross-checks against things the
scoring never looked at: the register values, the frame size, and the section types of
unrelated addresses in the dump.

## Confirming a match

A match is worth a second of scepticism. Cheap confirmations:

- **Registers.** Disassemble the faulting function and check the argument loads against
  the crash log. The modloader match had five independent agreements: `mov esi,[ebp+8]`
  matching ESI, `mov edi,ecx` matching EDI, `EBP-ESP = 0xC` matching exactly three
  pushes, the saved EBX slot matching the EBX register, and the return address sitting
  after the right `call`.
- **Sections.** Non-code addresses from the dump should land in `.data` or `.rdata`, not
  in the middle of `.text`. The recurring `0x69D67070` resolved to `.data` (a global) and
  `0x69D38A28` to `.rdata`.
- **Constants.** Values on the stack should reappear in the disassembly. `0x00B72F20`
  sitting in the crash frame turned out to be literally `push 0xb72f20` in that same
  constructor.
- **Logs.** If the module writes a log, the match predicts where it stops.

## Reading the state lines

```
SCM Op: 0x0, lDbg: 0 LastRendObj: 0
```

`SCM Op` is the last game-script opcode and `LastRendObj` the last rendered object. Both
zero means the game had not reached gameplay - a startup crash. Non-zero for both means it
died mid-frame while rendering.

ESP also dates the crash. In these builds the main thread's stack tops out at
`0x01780000`; an ESP within a couple of KB of that is only a handful of frames deep, which
means early startup rather than the main game loop. Do not read a shallow stack as
"a worker thread" - both reports here were the main thread.

## Limits

- **Packed binaries cannot be matched.** VMProtect, Themida, UPX and friends encrypt the
  on-disk bytes, so there is nothing to compare. `crashmatch` detects and reports these by
  section name instead of silently scoring them zero.
- **Wrong build, no match.** There is no partial credit for a near-miss version.
- **A match names where it crashed, not what corrupted it.** A module can fault on memory
  another module trampled. Everything here identifies the victim; the culprit needs more
  than one report.
