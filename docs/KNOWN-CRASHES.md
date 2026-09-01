# Known crashes

Check here before working a new report. Match on the shape of the crash, not on raw
addresses - those change every boot.

---

## 1. modloader.asi - pause-menu injection during startup

**Recognise it by**

- `SCM Op: 0x0` and `LastRendObj: 0` (never reached gameplay)
- ESP within ~2 KB of `0x01780000` (only a few frames deep)
- a four-deep chain inside one module of roughly 700 KB
- a game folder path sitting on the stack as a string
- fault is a read through a bad pointer, not a null one

**What it is**

Mod Loader's `Loader::Startup()` injects its own options page into the GTA pause menu.
The chain, at module-relative offsets:

| offset | what |
| --- | --- |
| `+0x1F671` | `Loader::Startup()` |
| `+0x1224E` | menu injection: reads the game's menu screen table at `0x008CE008`, checks the `EnableMenu` flag, `operator new(0x1258)` |
| `+0x0E487` | `AbstractFrontend` constructor |
| `+0x0A458` | `AbstractFrontendBase` constructor |
| `+0x0A34E` | **fault** - `cmp DWORD PTR [esi],0` |

The constructor lazily allocates room for 127 `CMenuScreen` entries
(`0x701E` bytes = 127 x `0xE2`) via `HeapAlloc`, and to decide whether that buffer already
exists it reads through a pointer held at `singleton+0x6C`. That pointer was garbage.

RTTI confirms the classes: `.?AVAbstractFrontend@@` and `.?AVAbstractFrontendBase@@`.

**Offsets are build-specific.** The table above is md5 `7bca6c02c326ad80b51c8ba4a3ab7081`
(700,928 bytes). A different build shifts everything; re-run `identify`.

**Fix**

Update `modloader.asi`. The 2026-08-08 build resolved it for the one reporter who hit it.
Failing that, `EnableMenu = false` in `modloader/modloader.ini` skips the whole path -
Mod Loader then logs `Menu disabled, not injecting one` and starts normally.

**Confirm before changing anything:** their `modloader/modloader.log` stops partway through
startup and never reaches its final line, `Mod Loader has started up!`.

**Not caused by Lua.** This runs during game init, before MoonLoader loads any script.

---

## 2. Graphics module during Present - unidentified

**Recognise it by**

- `SCM Op` non-zero and `LastRendObj` non-zero (mid-frame)
- `samp.dll+0x7167E` on the stack - SA-MP's `Present` call site (see
  [SAMP-INTERNALS.md](SAMP-INTERNALS.md))
- a faulting module of roughly 7 MB, well outside samp.dll
- several registers zero at once
- heap pointers scattered high (past `0x50000000`), i.e. heavy address-space use

**Status: never identified.** The reporter upgraded an outdated DXVK at the same time as
updating modloader, and the crashes stopped. That is consistent with a stale `d3d9.dll`
but was never proven - his old build was never supplied, so nothing was byte-matched.

A ~7 MB `d3d9.dll` is the right size class for DXVK, which is the leading suspect if this
recurs. Zeroed registers in an allocation path plus 1.4 GB of address space in use also
make plain memory exhaustion worth ruling out.

**If it recurs, ask for `d3d9.dll` first**, then any overlay that hooks Present (Discord,
OBS, MSI Afterburner, ShadowPlay), then whether `gta_sa.exe` is 4GB-patched.

---

## Cleared, for both reports above

Checked and matched nothing, so not worth re-checking on a similar report unless the
build differs: SAMPFUNCS.asi, MoonLoader.asi (v.026.5-beta), lua51.dll, CLEO.asi,
chat.asi, crashes.asi, FpsUp.asi, GraphicsTweaker.SA.asi, MapZoomFixerByDarkP1xel.ASI,
RefreshRateFixByDarkP1xel32.ASI, sensfix.asi, omp-client.dll, vorbisFile.dll, sqlite3.dll,
ssl.dll, iconv.dll, crypto_lua.dll, and all four samp.dll builds (R1, R3, R5, dl).
