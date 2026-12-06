# ELLA desktop shell (Tauri 2)

The browser tab has two limits that cannot be fixed in a page: it dies when the
tab closes, and the OS mutes mic work when the screen locks. A Tauri shell
removes both — a tray app that keeps the HUD alive.

## What is here

- `src-tauri/tauri.conf.json` — window + tray. The window points at the sidecar's
  `http://127.0.0.1:7317/` (the voice panel); `frontendDist: "../../web/dist"` is
  only the bundled fallback asset set.
- `src-tauri/icons/icon.ico` — 7 sizes from `icons/icon-512.png`. `tauri-build` refuses a
  Windows build that only has `icon.png` ("`icons/icon.ico` not found"), so this file is
  part of the build, not decoration.
- `src-tauri/src/main.rs` — starts the frozen backend, waits for its port and then
  loads the panel; tray menu (show / hide / quit); clicking the tray toggles the
  window, and closing the window hides her instead of quitting.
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

## Install on Windows, without surprises

Two ways in. The first needs nothing installed on your PC.

### 1. Download the built installer (recommended)

1. Start a build. The **Run workflow** button only appears once this workflow is on
   the default branch; until then, push a tag — GitHub → *Releases* → *Draft a new
   release* → target `feat/ella-voice-and-hud`, tag `v0.2.0-desktop.1` → publish — and
   the tag starts the same run. Either way it takes about 8–12 minutes on a Windows
   runner.
2. Open the finished run: <https://github.com/inamulhaqhere/ELLA/actions/workflows/windows-installer.yml>.
3. Download the artifact **`ella-windows-installer`**. It is a zip; the file inside is
   `ELLA_0.2.0_x64-setup.exe`.
4. Run it. Windows SmartScreen says "Windows protected your PC" because the installer
   is not code-signed — **More info → Run anyway**.
5. WebView2 is already installed on Windows 10/11 via Edge. On a stripped Windows
   Server image, install *Microsoft Edge WebView2 Runtime* first, or the window stays
   blank.
6. First launch opens the voice panel at `127.0.0.1:7317`. The backend takes a few
   seconds to boot; the shell waits for the port and then loads the page, so you get
   the panel instead of a "cannot reach" error.
7. The window's microphone needs permission: Windows Settings → Privacy → Microphone →
   allow desktop apps. Without it she hears nothing and the MIC button looks broken.
8. Keys (ElevenLabs / MiniMax / Gemini / model API) go in the panel's settings, or in
   the environment before launch. Nothing is baked into the installer.

Closing the window hides her to the tray; quitting is tray → **Quit**. To start with
Windows, Win+R → `shell:startup` → drop a shortcut to `ELLA.exe`.

### 2. Build it yourself on Windows

1. Install **Rust** from <https://rustup.rs> (accept the MSVC toolchain prompt) and
   **Node 20+**.
2. Install *Visual Studio Build Tools* with the **Desktop development with C++**
   workload — the Tauri sidecar build fails without a linker.
3. From the repo root:
   ```powershell
   pip install pyinstaller
   pyinstaller --clean --noconfirm desktop/sidecar.spec
   mkdir desktop\src-tauri\binaries
   copy dist\ella-server.exe desktop\src-tauri\binaries\ella-server-x86_64-pc-windows-msvc.exe
   npm run build
   cd desktop; npm install --no-save "@tauri-apps/cli@^2"; npx tauri build
   ```
4. The installer lands in `desktop\src-tauri\target\release\bundle\nsis\`.

The sidecar file name matters: `desktop/sidecar.spec` freezes
`scripts/ella_server.py` to `dist/ella-server.exe`, and Tauri only ships binaries
named `binaries/<name>-<target-triple>.exe` next to `ELLA.exe`. A wrong name is not a
build error — the app starts with no backend and only shows an empty window.

### If it misbehaves

| What you see | Cause | Fix |
|---|---|---|
| Window opens, page never loads | sidecar missing or misnamed | check `ella-server.exe` sits next to `ELLA.exe` in the install folder |
| `Address already in use` in the log | another ELLA is running | quit the tray icon, or kill the stray `ella-server.exe` |
| No sound, MIC does nothing | mic permission or no TTS key | Windows mic privacy setting; add an ElevenLabs/MiniMax/Gemini key |
| "Windows protected your PC" | unsigned installer | More info → Run anyway |
| Blank white window on Server SKU | WebView2 Runtime absent | install the WebView2 Runtime |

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
