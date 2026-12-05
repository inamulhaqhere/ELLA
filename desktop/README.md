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

## What is not done yet

- **Not built or run in this workspace.** There is no Rust toolchain or display
  here, so the scaffold is unverified; the first `npx tauri dev` may need a
  dependency version bump.
- The bridge is still started by `run.sh`, not bundled as a sidecar binary.
- Wake word on a locked screen needs a native microphone service inside the
  Rust side; today the tray keeps the page alive, and the page keeps the mic
  alive with an AudioWorklet clock (see `js/voice.js` `keepAlive`).
