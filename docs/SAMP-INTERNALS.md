# Reference facts

Things that were expensive to derive once and should never be derived twice.

## samp.dll

**`Base:` in a crash report is samp.dll's load base.** samp.dll has no DYNAMICBASE flag
and prefers `0x10000000`; when something else already holds that range the loader
relocates it, typically low (`0x03E10000` and `0x041C0000` in the two reports here).

**`samp.dll+0x7167E` is SA-MP's `Present` call site** in 0.3.7 R1. The bytes immediately
before it:

```
mov  edx,[ebp+0x18]     ; pDirtyRegion
mov  eax,ds:[samp+0x1A00A8]   ; the IDirect3DDevice9*
mov  ecx,[eax]          ; its vtable
push edx
mov  edx,[ebp+0x14]; push edx  ; hDestWindowOverride
mov  edx,[ebp+0x10]; push edx  ; pDestRect
mov  edx,[ebp+0x0C]; push edx  ; pSourceRect
push eax                ; this
call [ecx+0x44]         ; IDirect3DDevice9::Present
```

Five pushes into vtable offset `0x44` is `Present` - slot 17, after the 16 entries from
`QueryInterface` through `Reset`. Seeing this address on a stack means the crash is
downstream of SA-MP presenting a frame, i.e. in `d3d9.dll` or whatever is wrapping it.

The global device pointer is at `samp.dll+0x1A00A8` in that build.

**Identifying a reporter's samp.dll build** works the same way as module fingerprinting:
take a samp-range address off their stack and test which build has a real `call` ending
at that offset. Reference builds on this machine are listed in the `samp-dll-builds-on-disk`
memory; R1 is 2,199,552 bytes, R3 and R5 are both 1,204,224.

## Thread stacks

The main thread's stack in these builds tops out at **`0x01780000`**. Both reports had ESP
in `0x0177Fxxx`, one at startup and one mid-render, so a shallow stack there means *early*
rather than *another thread*. Judge which thread you are on from `SCM Op` and
`LastRendObj`, not from stack depth.

## modloader.asi

- Config lives in `modloader/modloader.ini`. `EnableMenu` gates the pause-menu injection,
  and its flag sits in `.data`; when false, startup logs `Menu disabled, not injecting one`.
- Startup logs `Mod Loader has started up!` as its **last** line, after every init step.
  If that line is missing, it died during startup - and the log tells you how far it got.
- Menu strings are GXT keys of the form `ML_F0E0`, `ML_ONN`, `ML_OFF`.
- It looks up game addresses through a translator object built with the string
  `"Mod Loader Plugin"`, so `push <gta_sa address>` immediately before a call on that
  object is an address translation, not a write.

## GTA SA addresses seen in these reports

| address | meaning |
| --- | --- |
| `0x008CE008` | `CMenuManager` screen table (`aScreen`) - what modloader extends |
| `0x00B72F20` | engine global, translated by modloader during the same constructor |
| `0xE2` | `sizeof(CMenuScreen)` = 226 bytes |

## Interpreting registers

Three or more registers reading zero at once usually means an allocation returned NULL and
nothing checked it. A single garbage-but-plausible pointer (`0x0586062C`) means a stale or
uninitialised pointer instead - different bug, different fix.

`EBP = 0` means the faulting function has no frame pointer, so the EBP chain starts at its
caller and the fault frame itself is invisible.
