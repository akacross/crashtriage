# open.mp client __fastfail at spawn - 2026-07-31

From `sampcmd.log`, the launcher that injects `samp.dll` + `omp-client.dll` into
`gta_sa.exe` and watches it with a gdb-lite debugger. Not a SA-MP crash report,
so none of the fingerprinting applies - the launcher names the module directly.

**Status: open.** Not diagnosed further; the setup has since changed.

> The `sampcmd.log` holding this entry has been overwritten by later sessions,
> so the raw record is gone. Only this summary survives.

## Signature

| | |
| --- | --- |
| Fault | `0xC0000409` **STACK_BUFFER_OVERRUN / `__fastfail`** |
| Faulting PC | `omp-client.dll+0xC463E` (`0x793A463E`, module @ `0x792E0000`, 1.88 MB) |
| When | 19.6 s after launch, at spawn-in |
| Server | `127.0.0.1:7777`, Horizon Roleplay |
| Environment | Wine 11.0 (CachyOS), Proton-cachyos-slr, SA-MP 0.3.7 + open.mp client |

## What makes it different from every other family here

`0xC0000409` is **not** an access violation (`0xC0000005`). Nothing dereferenced
a bad pointer. It is a deliberate `__fastfail`: omp-client's own code detected a
smashed stack cookie or failed a bounds/CFG check and killed the process on
purpose. The bug is in the open.mp client's compiled code.

## Timing

Cross-referenced with `moonloader.log` from the same session:

```
18:23:03.777  autobind fully initialized (b52)
18:23:18.83   autobind feature threads start (reacting to spawn)
18:23:19.276  gamestate 3, gangzone pool read, fastmap init, HRP handlers set
18:23:20.000  crash
```

It fires at spawn-in, while the server sends its RPC burst. autobind is active at
the same moment because it also reacts to spawn, which makes it a **suspect by
timing only** - the fault is inside omp-client's own compiled code, so no Lua is
executing at the fault.

## Leading theory

omp-client mishandling a spawn packet or RPC: server data into a fixed stack
buffer, overflow, cookie smash, `__fastfail`. The hook stack here is unusually
deep - open.mp client plus SAMPFUNCS, MoonLoader, CLEO, ModLoader and ~13 ASIs
under Wine - and **SAMPFUNCS deep-hooks samp's RPC path and is a known open.mp
conflict**.

## Tests, in order

1. **Drop `-omp` / `omp-client.dll`.** HRP is a SA-MP 0.3.7 server; plain
   `samp.dll` should connect. If the crash stops, the faulting component is gone.
2. If open.mp is wanted, remove **SAMPFUNCS.asi** and update omp-client.
3. One connect with autobind disabled, to confirm the timing correlation is
   incidental.
4. If only HRP triggers it, it is a specific packet - worth an open.mp bug report
   with the module list and offset `+0xC463E`.
