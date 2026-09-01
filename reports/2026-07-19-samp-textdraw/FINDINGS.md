# samp.dll text-render crash - 2026-07-19

One dump, the author's own machine, taken on a relog. Previously tracked as
"crash #6 - render-time fault, module `0x03F20000`, undiagnosed, name the
module".

**Status: module identified.** The fault is `samp.dll+0xF6E3`, called from
`modloader.asi`. It was never an unknown module.

## The correction

The dump reports:

```
Exception At Address: 0x03F2F6E3
Base: 0x03F20000
```

`Base` in a SA-MP crash report **is samp.dll's load base** - see
[SAMP-INTERNALS.md](../../docs/SAMP-INTERNALS.md). The earlier analysis read
`0x03F20000` as an unidentified third module and went looking for candidates
("moonloader.asi or a d3d/font layer"). It is samp.dll, and the fault is
`0x03F2F6E3 - 0x03F20000` = **samp.dll+0xF6E3**, i.e. inside SA-MP itself.

## The faulting instruction

Of the four samp.dll builds on hand, **only 0.3.7 R1** has an instruction
boundary at `0xF6E3`; in R3, R5 and the DL build that address lands mid-
instruction, which disqualifies them.

```
1000F6E1:  mov ebx, ecx           ; EBX = ECX
1000F6E3:  mov eax, [ebx]         ; <-- FAULT
1000F6E5:  push edi
1000F6E6:  xor edi, edi
```

The dump reports **`EBX = ECX = 0x000004CA`**, which is exactly what
`mov ebx,ecx` leaves behind, and `mov eax,[ebx]` then dereferences it. `0x4CA`
(1226) is a small integer, not an address - a `__thiscall` reached samp.dll with
an object pointer that was really a count or an id.

That also corrects the old reading of the registers. "None null, so not a null-
`this`" was true but drew the wrong conclusion: the object pointer is not null,
it is *bogus*, which faults just the same.

## The caller

The EBP chain returns into a module at `0x730xxxxx`, previously unnamed. Scored
against every local binary with the chained call-target test, `modloader.asi`
loaded at `0x73050000` wins at 8/12 with two verified chained targets, against a
next best of 4/12.

The call site immediately before the deepest return is a virtual dispatch:

```
1001EC60:  mov  eax, [ecx]        ; vtable
1001EC62:  lea  edx, [ebp+8]
1001EC65:  push edx
1001EC66:  call DWORD PTR [eax+8] ; virtual method, one argument
1001EC69:  ...                    ; <-- return address on the stack
```

So: modloader makes a virtual call, control ends up in samp.dll's text path, and
samp.dll faults on a `this` of `0x4CA`. Consistent with the rest of the stack -
gta_sa.exe CFont return addresses (`0x0053DFE2`, `0x0053EAA6`, `0x0053EAC4`,
`0x0053ECC2`) and two screen coordinates as floats (682.0, 384.0). SA-MP hooks
the game's font/print path, so a mod drawing text through the game API lands in
samp.dll's hook.

Confidence: the fault site is certain (register agreement is exact, and only one
build has an instruction there). The caller is probable rather than proven - 8/12
is a clear win but not the near-perfect chain seen elsewhere.

## Note on the earlier FactionBadge theory

The dump was committed alongside a hud `0.2.1` change that swapped
`safeGetPlayerColor` back to the raw `sampGetPlayerColor` for the local ped, and
the two were suspected of being linked. They are not. The fault is a bogus
`this` inside samp.dll's text rendering, reached from modloader - no Lua colour
value participates. The earlier analysis reached the same conclusion by a
different route (the swap is behaviourally identical for the local ped); the
module identification now makes it moot.

Marked "likely resolved" on 2026-07-24 after HUD/font rendering was reworked. No
recurrence since.
