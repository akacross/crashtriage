# wolly - 2026-08-31 - render crash - startup crash

**Status: solved, and fixed.** `modloader.asi+0xA34E`, crashing in Mod Loader's
pause-menu injection during startup. Reporter updated `modloader.asi` to the 2026-08-08
build and stopped crashing.

Signature catalogued as [known crash #1](../../docs/KNOWN-CRASHES.md).

## Identification

`modloader.asi`, md5 `7bca6c02c326ad80b51c8ba4a3ab7081`, 700,928 bytes, loaded at
`0x69CC0000`. This is **not** the build in the local game folder (`d023e046`, 672,768
bytes), which is why the first sweep across local binaries found nothing.

Score 10/12 against a next-best of 3/12, and every non-code address in the dump lands in
the right kind of section: `0x69D67070` in `.data` (a global the frames keep passing
around), `0x69D38A28` in `.rdata`.

## Call chain

Module-relative, verified instruction by instruction:

```
+0x1F671   after  call 0x100121F0    Loader::Startup()
+0x1224E   after  call 0x1000E460    menu injection
+0x0E487   after  call 0x1000E300    AbstractFrontend ctor
+0x0A458   after  call 0x1000A340    AbstractFrontendBase ctor
+0x0A34E   FAULT
```

Every return address sits exactly one instruction after a real `call`, and each call's
target is the entry of the function holding the next address down.

## The faulting function

```
1000A340:  push  ebp
1000A341:  mov   ebp, esp
1000A343:  push  ebx
1000A344:  push  esi
1000A345:  mov   esi, [ebp+8]        ; arg1 = 0586062C
1000A348:  push  edi
1000A349:  mov   edi, ecx            ; this = 01B8EF20
1000A34B:  mov   [edi+4], esi
1000A34E:  cmp   DWORD PTR [esi], 0  ; <-- reads 0586062C, unmapped
```

`arg1` is the address of a pointer slot at `singleton+0x6C`. The function lazily
`HeapAlloc`s `0x701E` bytes into it - 127 `CMenuScreen` entries at `0xE2` each - so Mod
Loader can extend the game's menu screen table at `0x008CE008` with its own page. The
check for "is it allocated yet" is the read that faults, because the singleton pointer
(`0x058605C0`) was garbage.

Note the neighbouring heap: every other modloader allocation in this dump sits in its
private heap at `0x01AF0000` (`0x01Bxxxxx` addresses). `0x058605C0` is nowhere near it,
which is what a stale or uninitialised pointer looks like rather than a legitimately freed one.

## Register cross-check

Five independent agreements between the crash log and the disassembly:

| crash log | disassembly | |
| --- | --- | --- |
| `EAX / ESI = 0586062C` | `mov esi,[ebp+8]`, and `[ebp+8]` on the stack is `0586062C` | match |
| `ECX / EDI = 01B8EF20` | `mov edi,ecx` | match |
| `EBP - ESP = 0xC` | exactly three pushes: ebx, esi, edi | match |
| `EBX = 01B8E288` | saved EBX sits at `[EBP-4]` on the stack | match |
| return `69CCA458` | the instruction after `call 1000A340` | match |

`EBX = 01B8E288` is also consistent with the menu object itself: `operator new(0x1258)`
returned it, and `this` (`01B8EF20`) is a member sub-object `0xC98` inside that block.

## Context recovered from the dump

- `SCM Op: 0x0`, `LastRendObj: 0` - never reached gameplay.
- ESP `0x0177F864`, about 1,948 bytes below the `0x01780000` stack top - a handful of
  frames deep, i.e. early startup on the main thread.
- Strings on the stack: `C:\Users\<user>\Desktop\high fps gta 2023` (the game folder) and
  `C:\Users\<user>\AppDa...` (truncated - the `+0220` line was lost in the paste).
- `0x00B72F20` in the crash frame is not a coincidence: it is literally `push 0xb72f20`
  at `1000E370` in the same constructor, an address translation.

## Not caused by the Lua mods

`Loader::Startup()` runs during game init, before MoonLoader loads any script, so no
combination of installed scripts can reach this code. All nine other ASIs he supplied were
checked and cleared.

## Resolution

Updated `modloader.asi` to the latest build (released 2026-08-08). No longer crashing.
He took the update route rather than the `EnableMenu = false` workaround.
