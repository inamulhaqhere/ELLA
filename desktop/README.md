# ELLA desktop shell (Tauri 2)

The browser tab has two limits that cannot be fixed in a page: it dies when the
tab closes, and the OS mutes mic work when the screen locks. A Tauri shell
removes both — a tray app that keeps the HUD alive.

## What is here

- `src-tauri/tauri.conf.json` — window + tray, loads the HUD from the repo root
  (`frontendDist: "../.."`), so there is no second copy of the app.
- `src-tauri/src/main.rs` — tray menu (show / hide / quit); clicking the tray
  toggles the window, and closing the window hides her instead of quitting.
- `src-tauri/Cargo.toml`, `capabilities/default.json` — Tauri 2 deps and the
  minimal permission set.
- `run.sh` — starts the local bridge and then the app.

## Build

Needs Rust (stable) and the platform webview: WebView2 on Windows, WebKitGTK on
Linux, WKWebView (ships with macOS).

```bash
cd desktop
npm install --no-save @tauri-apps/cli@^2
npx tauri dev        # window loads ../../index.html directly
npx tauri build      # installer in src-tauri/target/release/bundle
```

## What the installer gives you on Windows

`ELLA_<version>_x64-setup.exe` (built by *Actions → Windows installer*, or
`npx tauri build` on a Windows machine) installs one app that contains:

- the frozen FastAPI backend as a sidecar on `127.0.0.1:7317`,
- the voice panel at `/` (the window's home) and the HUD at `/hud/`,
- her hands on the PC: 54 actions in `server/pc.py`, reachable by voice at
  `/api/pc/intent` and by the **Computer** button in the panel.

The tray keeps the backend alive when the window is hidden, and switches
between the panel and the HUD. To start with Windows, put a shortcut to
`ELLA.exe` in `shell:startup` (Win+R → `shell:startup`).

PC control is loopback-only. To drive the machine from your phone, set
`ELLA_PC_TOKEN` before launching and send the same value in the `x-ella-pc`
header; every other non-local caller is refused.

Windows key paths: PowerShell (`-ExecutionPolicy Bypass -File`) for volume,
brightness, windows, typing, files and screenshots; `shutdown`, `netsh`,
`powercfg` and `rundll32` for power, Wi-Fi and the lock screen. Anything the
hardware refuses (brightness on an external monitor, for example) reports the
real error instead of pretending.

## What is not done yet

- **Not built or run in this workspace.** There is no Rust toolchain or display
  here, so the installer itself is unverified; the first `npx tauri build` may
  need a dependency version bump. The Python side (`server/pc.py`) is covered by
  `tests/test_pc.py`.
- Wake word on a locked screen needs a native microphone service inside the
  Rust side; today the tray keeps the page alive, and the page keeps the mic
  alive with an AudioWorklet clock (see `js/voice.js` `keepAlive`).
