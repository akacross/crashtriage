# samp.dll game-text buffer - 2026-08-18

Author's own machine, captured by `sampcmd` 2.3.0 rather than SA-MP's crash
handler, so the module is named directly and no fingerprinting is needed.

**Status: fault site identified, cause not.** `samp.dll+0xA0D03` writing through
a pointer that should have been valid for the whole process lifetime. The
evidence points at memory corruption rather than a bug in SA-MP's own logic, but
the log does not carry enough to prove it - see *What is missing* below.

## Signature

| | |
| --- | --- |
| Fault | `0xC0000005` ACCESS_VIOLATION at `samp.dll+0xA0D03` |
| Build | SA-MP 0.3.7 **R5** (see below) |
| samp.dll base | `0x02B20000` (Wine loads it here deterministically) |
| Session | started 21:07:04, crashed 23:23:56 - **8,212 s / 2 h 17 m in** |
| Environment | Wine 11.0 (CachyOS), 115 modules loaded |
| Server | `104.234.180.249` |

## Which build

`0xA0D03` is only an instruction boundary in **R5** (and the installed
`samp.dll`, which is byte-identical there). In R1 it is the last byte of a
`mov ds:...,al`, in R3 it lands inside a `mov ds:...,ax`, and in the DL build
inside a `lea eax,[esp]`. All three are disqualified - a fault address must be an
instruction start.

## The faulting code

The function begins at `0xA0CE0` and has five call sites.

```
100A0CF6:  mov eax, ds:0x10150334      ; global char* scratch buffer
100A0CFB:  mov ecx, [ebp+8]            ; the message text
100A0CFE:  push 0x200                  ; 512 = copy limit
100A0D03:  mov DWORD PTR [eax], 0      ; <-- FAULT, clear the buffer
100A0D09:  mov edx, ds:0x10150334
100A0D11:  call 0x100C77F0             ; copy text into the buffer
100A0D16:  mov ecx, ds:0x10150334
           ...                         ; sanitise: bytes 0x01-0x1F except 0x0A -> space
100A0D44:  push ds:0x10150334
100A0D4A:  mov eax, 0x69F2B0
100A0D4F:  call eax                    ; -> gta_sa.exe CMessages::AddMessage
```

So this is SA-MP's **game-text display path**: take a server-supplied string,
clear a scratch buffer, copy the text in with a 512-byte limit, strip control
characters, hand it to the game's message system. The fault is the very first
write - clearing the buffer.

## Why the pointer should have been valid

The global at `samp.dll+0x150334` (runtime `0x02C70334`) is written in exactly
**one** place in the entire DLL:

```
100A0890:  push 0x201                  ; 513 bytes
100A0895:  push 1
100A0897:  call 0x100C6982             ; calloc(1, 513)
100A089F:  mov ds:0x10150334, eax
```

Allocated once at init, never freed, never reassigned - there is no second write
and no matching `free` anywhere in the binary. Five references total: one write,
four reads, all four in the faulting function.

That is what makes this interesting. The game ran for **2 h 17 m**, so this path
had almost certainly run many times successfully before it faulted. A pointer
that is set once, never freed, and works for two hours does not become invalid on
its own. Either the global was overwritten, or the heap block it points to was
unmapped underneath it. Both mean something outside samp.dll wrote where it
should not have.

The alternative - that `calloc` returned NULL at startup and this was simply the
first game text of the session - is possible but implausible after that long.

## What is missing, and how to fix it permanently

The log records the exception **address** but not the **faulting address**, which
is exactly the value that would decide this:

- `EAX = 0` -> the global was zeroed or never set
- `EAX` = small garbage -> the global was overwritten
- `EAX` = a plausible heap pointer -> the 513-byte block was unmapped

`sampcmd`'s `src/monitor.cpp` already has the `EXCEPTION_RECORD` in hand as `er`
and reads only `ExceptionCode` and `ExceptionAddress`. For an access violation
the record also carries, with no `GetThreadContext` call and no extra
permissions:

- `er.ExceptionInformation[0]` - 0 read, 1 write, 8 DEP violation
- `er.ExceptionInformation[1]` - the address that could not be accessed

Logging those two (guarded by `er.NumberParameters >= 2`) turns every future
access violation from "somewhere in this function" into "this exact pointer was
this exact value".

**This is now implemented** (`src/monitor.cpp`, uncommitted at the time of
writing): `record_access` pulls the pair out of the record, attributes the
address to a module when it genuinely falls inside one, and `describe_access`
renders it into both log lines and a new `accessing :` line in the report. On a
repeat of this crash it would print one of:

```
accessing   : writing 0x00000000 (low address - a null, or a count/index used as a pointer)
accessing   : writing 0x02C70334 (samp.dll+0x150334)
accessing   : writing 0x1A2B3C40
```

which distinguishes null global / corrupted global / unmapped block on sight.
It also covers `EXCEPTION_IN_PAGE_ERROR`, which carries the same two parameters.

## Notes from the module list

- `sampcmd` logs all 115 modules with their bases - the thing every SA-MP crash
  report lacks. Worth capturing on any crash where the module is in doubt.
- `samp.dll` at `0x02B20000` matches the base seen in the
  [D3DX render family](../2026-07-22-d3dx-render/FINDINGS.md); under Wine this is
  not ASLR-randomised, which is why the fault addresses in that family never
  shifted between dumps.
- `dsdmo.dll` (DirectSound DMO) loaded at 22:34:53, about 49 minutes before the
  crash, long after startup. Probably a sound effect being instantiated on
  demand, noted only because it is the sole late module load in the session.

## Not a known family

Different module and offset from all six catalogued crashes. Closest in *shape*
is the D3DX render family - both are "a resource that should still be there
isn't" - but that one faults in the renderer during teardown, and this one faults
2 h into normal play in SA-MP's own text path.

## If it recurs

1. Rebuild and deploy the patched `sampcmd` before anything else. Without the
   faulting address a second dump adds almost nothing.
2. With the faulting address in hand: if the global is corrupted, set a
   watchpoint on `0x02C70334` (base + `0x150334`) and let it run.
3. Note what was on screen. Game text is server-driven, so a specific server
   message may be the trigger rather than a coincidence of timing.
