# HQ dispatch crashes - 2026-07-18

Four dumps (`report-1`, `-2`, `-3`, `-5`), all the same crash, from a player on
Horizon Roleplay. Every one fires while a faction/HQ dispatch broadcast is being
processed.

**Status: mechanism now confirmed by disassembly.** `lua51.dll+0x4C713`, a
`strlen` loop reading through a **null C string pointer**. Guards shipped in
autobind b34; end-to-end validation with handlers re-enabled is still owed.

## What was known before

The offset pattern was worked out from the dumps alone: all four faults end in
`...C713`, and sibling stack addresses shift by the same delta between reports,
so it is one instruction in one module at a different ASLR base each session.
Attributed to `lua51.dll+0x4C713` and described as "the generic native-called-
from-Lua faulted return site".

| Report | Fault | Derived base | Trigger line |
| --- | --- | --- | --- |
| 1 | `0x714AC713` | `0x71460000` | "Basit Uchiha is requesting immediate backup at Little Mexico" |
| 2 | `0x71D8C713` | `0x71D40000` | "Raymond Rockwell is requesting immediate backup at Verdant Bluffs" |
| 3 | `0x729AC713` | `0x72960000` | "HQ: Suspect: ... Possession of controlled substances" |
| 5 | `0x71C4C713` | `0x71C00000` | "HQ: Suspect: ... Attempted Murder [HR]" |

## What the disassembly adds

The attribution is correct, and the *mechanism* is now visible. At
`lua51.dll+0x4C713`:

```
1004C702:  call 0x10016670
1004C707:  mov  ecx, [esp+0x28]     ; load a C string pointer  -> NULL
1004C70B:  add  esp, 0x14
1004C70E:  mov  esi, ecx            ; ESI = ECX = 0
1004C710:  lea  edx, [esi+1]
1004C713:  mov  al, BYTE PTR [esi]  ; <-- FAULT, strlen loop
1004C715:  inc  esi
1004C716:  test al, al
1004C718:  jne  0x1004C713
1004C71A:  sub  esi, edx            ; length = end - start
1004C71C:  push esi                 ; push len
1004C71D:  push ecx                 ; push str
```

This is **`strlen` on a null pointer**, inside a routine that computes a C
string's length and then pushes `(string, length)` - a C string being converted
into a Lua string.

All four dumps report **`ECX = 0` and `ESI = 0` together**, which is exactly what
`mov ecx,[esp+0x28]` / `mov esi,ecx` produce when the loaded pointer is null. The
registers do not merely permit this reading, they are produced by it.

**samp.dll is ruled out.** It was the only other candidate scoring equally on
call-preceded return addresses, but `samp.dll+0x4C713` is not an instruction
boundary at all - it lands on the last byte of a `cmp eax,3`. Only lua51.dll has
a real instruction there, and that instruction dereferences the register the
dumps report as zero.

## What this means for the competing theories

Two explanations were on the table. This settles which one fits.

- The **b30 colour-path theory** (`-1` -> `sampGetPlayerColor` -> pool index
  `[-1]`) predicts a bad *index*, producing a wild pointer and a `__thiscall` on
  garbage. It does not predict a null C string reaching a string-length routine.
  It was already doubted because a b31 client carrying the guards still crashed.
- The **name-resolution theory** predicts precisely this: `sampGetPlayerNickname`
  runs `ffi.string(playerpool():GetName(i))` with no null guard, and
  `ffi.string(NULL)` calls `strlen(NULL)`. That is the faulting instruction.

So the refined theory is the one the machine code supports. It also explains the
trigger asymmetry: a dispatch line names a player who is usually **not streamed**,
so the pool scan runs to completion and hits an entry whose `GetName` returns
null, while a normal chat speaker is found early.

## Independent corroboration

The author's isolation test (2026-07-18) - commenting out the HRP
`onServerMessage` handler table and giving that build to the crashing user, who
then played an extended session with no crash - puts the fault on a path reached
through those handlers. The handlers funnel into `resolvePlayerId` ->
`sampGetPlayerIdByNickname`'s full-pool scan, which is the loop that calls
`ffi.string` on each `GetName` result.

## A caveat on the evidence

Four dumps sound like four independent confirmations. They are not: all four
carry the *same* module-relative offsets (`...C713` fault, `...73EB` and
`...4360` returns), so for the purpose of identifying the module they are one
test repeated four times. What makes the attribution solid is the disassembly and
the register agreement, not the count of dumps.

## The autobind-side fix

Two rounds, in the mod repo:

- **b30** added a validated chokepoint in `utils.lua` -
  `isValidPlayerId` / `resolvePlayerId` / `safeGetPlayerColor` - so every
  nickname -> id -> native chain runs through one place. `chat.lua` and
  `wanted.lua` normalise `-1` to `nil`, and SF.lua's `sampIsPlayerConnected`
  bounds-checks the id at the source. This fixed a real latent bug: `-1` is
  **truthy in Lua**, so `if playerId then` let it straight through into a pool
  index of `[-1]`. It was not, however, the crash being reported - a b31 client
  carrying these guards still crashed, and the disassembly above shows a null
  string rather than a bad index.
- **b34** added the null guards on `sampGetPlayerNickname` /
  `sampIsPlayerConnected` that target the mechanism this dump actually shows.

## Still owed

Ship a build with the b34 null guards **and** the HRP handlers enabled to the
same user, and confirm. The isolation test ran with the handlers off entirely, so
nothing yet proves the guards are sufficient rather than the handlers merely
being absent.
