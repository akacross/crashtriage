# D3DX render fault - 2026-07-22 / 07-29

Three dumps (tracked historically as #7, #8, #9), all the same fault, on the
author's own Wine/Linux setup.

**Status: open.** Attributed to `d3dx9_43.dll+0x1C77F1` - MoonLoader's Direct3D 9
font and sprite renderer - faulting as the device tears down.

> **The raw dumps were not preserved.** They were pasted into a chat session and
> only the analysis survived, so nothing here can be re-derived with
> `crashmatch`. Save the raw text next time; it is the only artifact that keeps
> its value after the conclusion changes.

## Signature

| | |
| --- | --- |
| Fault | `0x78A277F1` (dump #8: `0x78A277D6`, 27 bytes earlier, same function) |
| samp.dll base | `0x02B20000` |
| Render context (`EBP`) | `0x051B01C0`, identical across all three |
| First stack param | `0xFFFFD8F0` = -10000 |
| Call chain | `0x78A69325 / 0x78A2280D / 0x78A44360 / 0x78A47AFB / 0x78A61952 / 0x78A692F0` |

The base did not shift between dumps and the chain is byte-for-byte identical, so
this is one machine hitting one deterministic fault, not an ASLR family.

## Why the module attribution changed twice

Worth reading as a cautionary tale, because both wrong answers looked convincing.

1. **"A ~5 MB module, therefore a GPU driver."** The chain spans `0x78A22xxx` to
   `0x78EBC510` and was read as one large module, which suggested a display
   driver. Wrong premise: on this Wine setup that address range is a **dense
   stack of ~30 small modules** packed `0x20000`-`0x60000` apart. A normal call
   chain threads through a dozen of them and only looks like one big module.
2. **"DXVK d3d9.dll, matched by size."** Also wrong, and wrong for an instructive
   reason - it was matched by *file size* rather than by code. A real module list
   from `sampcmd.log` (2026-07-31) put DXVK's `d3d9.dll` at `0x79C20000`, about
   11 MB away from the fault.

On the real layout the fault and its whole immediate caller cluster
(`0x78A277F1`..`0x78A692F0`) land in **`d3dx9_43.dll` @ `0x78860000`**, offsets
`0x1C77F1`-`0x2092F0`. Frames just above map into `crashes.asi` (the crash
handler, expected on a crashing stack) and `CLEO.asi`.

`ECX = 0xF5F5F5F6` and `EAX = 0xC7FFFFFE` read like a dereference through freed
or relocated memory - drawing against a resource released during teardown.

## Trigger

Originally reproduced with `/ab testchat debug bodyguard`, which floods the chat
renderer, and that led to a "chat-flood" theory. Dump #9 killed it: a plain `/q`
quit, no replay and no burst, hits the identical fault. The common factor is text
being rasterized through D3DX while the device is being released, not volume.

Severity is therefore higher than "debug command only" - an ordinary player
quitting can hit it.

## autobind is exonerated for dump #9

`moonloader.log` shows a clean unload immediately before the dump - textures
released, downloads uninitialized, commands unregistered, configs saved, script
terminated - and the logged script pointer `02358DEC` is the same value sitting
at `+0140`/`+0164` on the crash stack, tying the log to this dump. autobind's
`onScriptTerminate` ran to completion and it terminated *before* the crash.

## Mitigation applied (2026-08-20)

Since the fault is a D3DX draw against a resource freed during teardown, the
mitigation is that nothing should still be drawing once teardown starts. An audit
of every script in the moonloader root that draws found `carbCrosshair` was the
**only** one already gated - autobind included, with 12 draw sites. Eight scripts
got the gate:

| Script | Entry points gated |
| --- | --- |
| `autobind` | OnFrame + the real `onD3DPresent` + the bootstrap `onD3DPresent` |
| `fastmap` | OnFrame + `onD3DPresent` |
| `autofps` | `frameActive()` (covers both frames) + `onD3DPresent` |
| `autologin` | OnFrame (folded into the existing `window[0]` condition) |
| `wanted`, `badge`, `driving`, `reports` | OnFrame |

**The pattern**, three parts, taken from carbCrosshair:

1. a file-local `terminating` flag beside the script refs;
2. `not terminating` in the OnFrame condition, or an early
   `if terminating then return end` in `onD3DPresent`;
3. the flag set as the **first** statement in `onScriptTerminate` - before any
   teardown step, because every one of them can yield or fault, and the renderer
   must not still be drawing while it does.

**The flag must be a true upvalue.** Verify it:

```bash
luajit -bl <script> | grep 'G\(GET\|SET\).*"terminating"'
```

That must print nothing. A `terminating` that resolved as a *global* would read
nil in the condition, gate nothing, and look exactly like a working fix.

Autobind's HUD is covered transitively rather than per call: `drawElements` and
`dragElements` run inside `d3dPresentTick`, reached only through the gated
`onD3DPresent`, and the bootstrap `renderFontDrawText` calls sit inside
`drawBootstrapWindow`, reached only through the gated bootstrap handler.

**Two scripts are deliberately not gated.** `admintools` is a protected build,
not ours to edit. `VehicleExplosionTimer` is in no MANIFEST table, has no author
header, and draws with `renderFontDrawText` inside a `main()` loop with no
`onScriptTerminate` at all - it is exposed on `/q`, but gating it means adding a
terminate handler to an unowned 28-line script. Both are open.

**The no-ped half was not applied, and that is a judgement call.** carbCrosshair
bails on `not doesCharExist(PLAYER_PED)` because a crosshair without a ped is
meaningless. That does not generalise: `wanted`'s overlay draws a suspect list
that needs no ped and already runs `guards = {spawned = false}`, so a blanket
no-ped bail would suppress overlays in states they are wanted in. Apply it per
script, where the renderer actually reads ped data.

**Unverified against the crash itself** - the fault was never reproducible on
demand, so this is the documented mitigation applied as specified, not a
confirmed fix. The steps below and a real `/q` are what would prove it.

## Next steps

1. `dxvk.conf`: set `enableMemoryDefrag = false` and `enableAsync = false`, then
   hammer `/q` and normal play. Both are all-downside for GTA SA.
2. If it persists, `allowFse = false` to remove the fullscreen-exclusive teardown
   race.
3. Get DXVK's own log (`DXVK_LOG_LEVEL=info`); it names the last Vulkan calls.
4. Test stock upstream DXVK rather than the gplasync fork.
5. Driver/Wine last - the fault PC is in the D3DX layer, not the driver.
