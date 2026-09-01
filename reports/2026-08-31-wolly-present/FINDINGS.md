# wolly - 2026-08-31 - render crash

**Status: not reproducing, never identified.** The faulting module was never supplied, so
nothing was byte-matched. The reporter upgraded an outdated DXVK at the same time as
updating modloader and the crashes stopped, which makes attribution inferential rather
than proven.

Signature catalogued as [known crash #2](../../docs/KNOWN-CRASHES.md).

## What the report gives

| | |
| --- | --- |
| fault | `0x698C2C70`, with `EAX = ECX = EBP = 0` |
| samp.dll base | `0x03E10000` - the fault is ~1.6 GB outside it |
| state | `SCM Op: 0x6BD`, `LastRendObj: 19037` - in gameplay, actively rendering |
| thread | main thread, ESP `0x0177F234` |

## Call stack

`EBP = 0`, so the faulting function has no frame pointer and does not appear in the chain.
Three chains exist in the dump and only one is live; the tool now tries all of them:

```
frame 0177F2D8 -> ret 0x698C26DE, 0x69A39D88     <- likely live (lowest frame)
frame 0177F320 -> ret 0x69425832, 0x03E8167E
frame 0177F44C -> ret 0x77D355CB, 0x655A4504, 0x65530166   (ntdll + another module)
```

The first is most likely live: it starts deepest, and its return address is only `0x592`
from the fault, i.e. a neighbouring function. Either way both point into the same module
band.

## What is on the stack

**SA-MP was presenting a frame.** `0x03E8167E` is `samp.dll+0x7167E`, which in 0.3.7 R1
is the instruction immediately after `call [ecx+0x44]` on the D3D device - five pushes
into vtable slot `0x44`, which is `IDirect3DDevice9::Present`. Full disassembly in
[SAMP-INTERNALS.md](../../docs/SAMP-INTERNALS.md).

**The faulting module is roughly 7 MB.** Code addresses cluster from `0x69425832` to
`0x69A9C4E0`, and `0x693C0000` - 64KB-aligned, the shape of a module base - sits on the
stack at `0177F34C`. Taking that as the base puts the fault at `+0x502C70` and the
furthest address at `+0x6DC4E0`, so the module is at least 6.9 MB. Two other bands appear
(`0x681Bxxxx-0x681Dxxxx` and `0x6544xxxx-0x655Axxxx`) plus ntdll at `0x77Cxxxxx`.

**Three registers zero at once** is what an unchecked failed allocation looks like.

**Heap pointers reach `0x59455AF0`**, so over 1.4 GB of user address space was in use.
Worth ruling out plain exhaustion in a 32-bit process.

**A DIB header at ESP+0x74**: `biSize=40`, `biWidth=1280`, `biHeight=-1280` (top-down),
`biPlanes=1`, `biBitCount=32`. A 1280x1280 32bpp top-down bitmap. Not one of the mods'
assets - the fastmap map texture is 4096x4096 DXT1.

## What was ruled out

All ten ASIs he supplied, at every possible load base, plus every local binary. Nothing
scored above noise. His `d3d9.dll` was never supplied, and the local DXVK build was tested
at the hypothesised base and did not match - so his was a different version.

## If it recurs

1. **`d3d9.dll`** - the exact build in use at crash time. Highest value by far.
2. Any overlay hooking Present: Discord, OBS, MSI Afterburner, ShadowPlay.
3. Whether `gta_sa.exe` is 4GB-patched.

`crashmatch.py identify` will pin it in minutes once the DLL exists locally.
