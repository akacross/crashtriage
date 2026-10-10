# Known crashes

Check here before working a new report. Match on the **shape** of the crash - the
faulting instruction, the register pattern, the state lines - never on raw
addresses, which change every boot.

| # | Signature | Module | Status |
| --- | --- | --- | --- |
| 1 | `strlen` on NULL from a Lua string push | `lua51.dll+0x4C713` | mechanism confirmed, guards shipped, validation owed |
| 2 | `this` is a small integer in SA-MP's text path | `samp.dll` (R1) `+0xF6E3` | identified, no recurrence |
| 3 | D3DX draw during device teardown | `d3dx9_43.dll+0x1C77F1` | open, mitigated |
| 4 | `__fastfail` stack-cookie kill at spawn | `omp-client.dll+0xC463E` | open |
| 5 | pause-menu injection at startup | `modloader.asi+0xA34E` | fixed by updating modloader |
| 6 | fault under `Present`, ~7 MB module | unidentified | not reproducing |
| 7 | write through samp's game-text scratch buffer | `samp.dll` (R5) `+0xA0D03` | fault site known, cause not |
| 8 | lanes `abort()` after `CreateThread` fails: address space exhausted | `core.dll` (lanes) `+0xFAC1` | cause found, fixed in akacross.textures 0.3.1 |

---

## 1. lua51.dll - null C string reaching a Lua string push

**Recognise it by:** `ECX = 0` **and** `ESI = 0` together, `SCM Op 0x685`, a chat
line visible as a string on the stack, and a fault address ending `...C713`.

**What it is:** a `strlen` loop at `lua51.dll+0x4C713` reading through a null
pointer, inside a routine that measures a C string and pushes `(string, length)`
into Lua. In practice: `ffi.string(NULL)`. The registers are produced by
`mov ecx,[esp+0x28]` / `mov esi,ecx` loading null, so the register state is not
merely consistent - it is explained.

**Reached from:** autobind's HRP `onServerMessage` handlers ->
`resolvePlayerId` -> `sampGetPlayerIdByNickname`, which scans the whole player
pool calling `ffi.string(playerpool():GetName(i))` with no null guard. Dispatch
lines name players who are usually not streamed, so the scan runs to completion
and reaches an entry whose `GetName` returns null; a normal chat speaker is found
early. Confirmed by isolation test: with the handler table commented out, the
crash stops.

**Fix:** null-guard the pointer before `ffi.string`. Guards shipped in autobind
b34. Still owed: a build with guards **and** handlers enabled, confirmed by the
affected user.

See [the report](../reports/2026-07-18-hq-dispatch/FINDINGS.md).

---

## 2. samp.dll - bogus `this` in the text path

**Recognise it by:** the fault address being *just past* the reported `Base`
(i.e. inside samp.dll), `EBX = ECX` holding a small integer, gta_sa.exe CFont
return addresses (`0x0053Exxx`) and screen coordinates as floats on the stack.

**What it is:** `samp.dll+0xF6E3` (0.3.7 R1 only - the other builds have no
instruction boundary there) doing `mov ebx,ecx` / `mov eax,[ebx]` with
`ECX = 0x4CA`. A `__thiscall` arrived with a count or id where an object pointer
belonged.

**Reached from:** `modloader.asi` via a virtual call, into SA-MP's hook on the
game's font/print path.

**Remember:** `Base` in a SA-MP crash report is samp.dll's base. A fault a few KB
past it is *inside samp.dll*, not an unknown module - this one was chased as an
unidentified module for weeks.

See [the report](../reports/2026-07-19-samp-textdraw/FINDINGS.md).

---

## 3. d3dx9_43.dll - draw during device teardown

**Recognise it by:** `EBP = 0x051B01C0` (a stable render context), `0xFFFFD8F0`
(-10000) as the first stack parameter, `ECX = 0xF5F5F5F6`, and a call chain in
one `0x78Axxxxx` cluster. Trigger is typically `/q`.

**What it is:** MoonLoader's D3DX font/sprite renderer drawing against a resource
freed as the device is released. Mitigated by gating every script's render
callbacks on terminate; unverified against the crash itself.

**Two wrong attributions to avoid repeating:** a wide address range is not
evidence of one large module (under Wine it is often ~30 small ones packed
together), and matching a module by **file size** is not matching it at all.

See [the report](../reports/2026-07-22-d3dx-render/FINDINGS.md).

---

## 4. omp-client.dll - `__fastfail` at spawn

**Recognise it by:** fault code `0xC0000409`, not `0xC0000005`. Nothing
dereferenced anything - the open.mp client detected a smashed stack cookie and
killed the process itself. Fires ~20 s after launch, at spawn-in.

First test is always: drop `omp-client.dll` and connect with plain `samp.dll`.
SAMPFUNCS deep-hooks the RPC path and is a known open.mp conflict.

See [the report](../reports/2026-07-31-ompclient-spawn/FINDINGS.md).

---

## 5. modloader.asi - pause-menu injection during startup

**Recognise it by:** `SCM Op: 0x0` and `LastRendObj: 0` (never reached
gameplay), ESP within ~2 KB of the stack top, a four-deep chain inside one ~700
KB module, and a game folder path sitting on the stack as a string.

**What it is:** `Loader::Startup()` injecting Mod Loader's options page into the
GTA pause menu. The chain, module-relative:

| offset | what |
| --- | --- |
| `+0x1F671` | `Loader::Startup()` |
| `+0x1224E` | menu injection: reads the menu screen table at `0x008CE008`, checks `EnableMenu`, `operator new(0x1258)` |
| `+0x0E487` | `AbstractFrontend` constructor |
| `+0x0A458` | `AbstractFrontendBase` constructor |
| `+0x0A34E` | **fault** - `cmp DWORD PTR [esi],0` through a garbage pointer |

Offsets are for md5 `7bca6c02c326ad80b51c8ba4a3ab7081` (700,928 bytes); a
different build shifts everything.

**Fix:** update `modloader.asi` (the 2026-08-08 build resolved it), or set
`EnableMenu = false` in `modloader/modloader.ini` to skip the path entirely.
**Confirm first:** their `modloader/modloader.log` stops before its last line,
`Mod Loader has started up!`.

**Not caused by Lua** - this runs before MoonLoader loads any script.

See [the report](../reports/2026-08-31-wolly-startup/FINDINGS.md).

---

## 6. Unidentified graphics module under Present

**Recognise it by:** `SCM Op` and `LastRendObj` both non-zero (mid-frame),
`samp.dll+0x7167E` on the stack (SA-MP's `Present` call site, see
[SAMP-INTERNALS.md](SAMP-INTERNALS.md)), several registers zero at once, and heap
pointers scattered past `0x50000000`.

Never identified - the module was never supplied. Stopped after the reporter
upgraded an outdated DXVK, which is consistent but unproven. **If it recurs, ask
for `d3d9.dll` first.**

See [the report](../reports/2026-08-31-wolly-present/FINDINGS.md).

---

## 7. samp.dll - game-text scratch buffer pointer

**Recognise it by:** an access violation at `samp.dll+0xA0D03` (R5), deep into a
long session, with no SA-MP crash report because `sampcmd` caught it first.

**What it is:** `mov DWORD PTR [eax],0` clearing SA-MP's 513-byte game-text
scratch buffer before copying a server-supplied string into it. The pointer
comes from a global written exactly once at init from `calloc(1, 0x201)` and
never freed, so after two hours of working game text it should not be invalid.
That makes corruption the leading explanation - either the global was
overwritten or its heap block was unmapped.

**Unresolved because the faulting address was not logged.** `sampcmd` recorded
the exception address but not `ExceptionInformation[1]`, which is the one value
that separates "null global", "corrupted global" and "unmapped block". That gap
is now fixed in sampcmd (`accessing :` in the report); deploy the new build
before chasing this one again.

See [the report](../reports/2026-08-18-samp-gametext/FINDINGS.md).

---

## Repeat offenders

**modloader.asi, families 2 and 5** - once calling into samp.dll's text path,
once faulting in its own menu injection. Different builds and different faults,
so not one bug, but on any new report it is worth checking modloader's version
early.

**samp.dll, families 2 and 7 - and note they need different builds to decode.**
Family 2 only resolves against **R1**, family 7 only against **R5**, both from
the same machine months apart. The installed `samp.dll` gets swapped, so never
assume the build: test the fault offset against every build on hand and keep only
the one where it lands on an instruction boundary. That single check has
identified the build in every samp.dll case here.

## Cleared, across all reports here

Checked and matched nothing: SAMPFUNCS.asi, MoonLoader.asi (v.026.5-beta),
CLEO.asi, chat.asi, crashes.asi, FpsUp.asi, GraphicsTweaker.SA.asi,
MapZoomFixerByDarkP1xel.ASI, RefreshRateFixByDarkP1xel32.ASI, sensfix.asi,
omp-client.dll, vorbisFile.dll, sqlite3.dll, ssl.dll, iconv.dll, crypto_lua.dll,
and the samp.dll builds other than the one named in each family.

---

## 8. lanes core.dll - abort() after a failed Win32 call

**Recognise it by:** `0xC0000409 __fastfail` at `core.dll+0xFAC1` (`int 0x29`,
code 7 = abort), when that `core.dll` is `lib\lanes\core.dll`. Check the
instruction: socket's and mime's `core.dll` have nothing there. sampcmd from
c128747 on also reports
`debug break : int3 at core.dll+0xA256 edi->'<Win32 call>' stack: '<error text>'`:
lanes' `FAIL()` (RVA 0xA1F0) prints that to a stderr the game does not have, hits
`int3`, then aborts. FAIL covers CreateThread, WaitForSingleObject,
SleepConditionVariableCS, TerminateThread, SetThreadPriority and SystemTimeToFileTime.

**What it was (2026-10-09):** `CreateThread` -> "Not enough memory", 26-32 s after
launch, twice in a row. akacross.textures started a lane per file read, and a
finished lane keeps its Lua state and the bytes it read until the GC collects
its handle. The handle is a few bytes in the Lua heap, so nothing triggers that
collection. fastmap streams map tiles through the loader. After the 2026-10-09
/perf work cut allocation almost to nothing, about 4 MB of address space per read
piled up until a thread stack could not be reserved. Measured under Proton: 300
reads held 1.2 GB, and one full GC freed it all.

**Fix:** akacross.textures 0.3.1 has one reader lane per loader, fed over its
linda. The same 300 reads now cost 13 MB. Any other code that starts a lane per
request on a hot path has the same failure mode.

