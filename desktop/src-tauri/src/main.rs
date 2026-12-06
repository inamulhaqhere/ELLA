// ELLA desktop shell: one window, a tray, and the backend sidecar.
// The UI is the HUD served by the sidecar on 127.0.0.1, so there is exactly one
// origin for /api, /ws and the static build - the same app the browser gets.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::{SocketAddr, TcpStream};
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    Manager, RunEvent,
};

const HUD_PORT: &str = "7317";

struct Sidecar(Mutex<Option<Child>>);

fn sidecar_path() -> Option<std::path::PathBuf> {
    let dir = std::env::current_exe().ok()?.parent()?.to_path_buf();
    let name = if cfg!(windows) { "ella-server.exe" } else { "ella-server" };
    let path = dir.join(name);
    if path.exists() {
        Some(path)
    } else {
        None
    }
}

fn start_sidecar() -> Option<Child> {
    let path = sidecar_path()?;
    let mut cmd = Command::new(path);
    cmd.env("ELLA_PORT", HUD_PORT);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        // CREATE_NO_WINDOW: the backend must not flash a console behind the HUD.
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    match cmd.spawn() {
        Ok(child) => Some(child),
        Err(err) => {
            eprintln!("[ella] sidecar failed to start: {err}");
            None
        }
    }
}

fn stop_sidecar(app: &tauri::AppHandle) {
    if let Some(state) = app.try_state::<Sidecar>() {
        if let Ok(mut guard) = state.0.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
            }
        }
    }
}

fn toggle_window(app: &tauri::AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let visible = w.is_visible().unwrap_or(false);
        if visible {
            let _ = w.hide();
        } else {
            let _ = w.show();
            let _ = w.set_focus();
        }
    }
}

// The window is configured to open the panel, but the frozen backend needs a
// moment to boot: without this wait the first launch lands on the webview's
// "cannot reach 127.0.0.1" page and never retries on its own.
fn backend_ready(port: &str, budget: Duration) -> bool {
    let addr: SocketAddr = match format!("127.0.0.1:{port}").parse() {
        Ok(addr) => addr,
        Err(_) => return false,
    };
    let deadline = Instant::now() + budget;
    while Instant::now() < deadline {
        if TcpStream::connect_timeout(&addr, Duration::from_millis(250)).is_ok() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(150));
    }
    false
}

// Both screens are served by the same sidecar: the panel at /, the HUD at /hud/.
// The tray switches between them without restarting the backend.
fn go(app: &tauri::AppHandle, path: &str) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.set_focus();
        if let Ok(url) = format!("http://127.0.0.1:{HUD_PORT}{path}").parse::<tauri::Url>() {
            // A real navigation, not eval: eval cannot run on an error page.
            let _ = w.navigate(url);
        }
    }
}

fn main() {
    let app = tauri::Builder::default()
        .setup(|app| {
            app.manage(Sidecar(Mutex::new(start_sidecar())));

            {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    if backend_ready(HUD_PORT, Duration::from_secs(30)) {
                        go(&handle, "/");
                    }
                });
            }

            let show = MenuItem::with_id(app, "show", "Show ELLA", true, None::<&str>)?;
            let panel = MenuItem::with_id(app, "panel", "Voice panel", true, None::<&str>)?;
            let hud = MenuItem::with_id(app, "hud", "HUD", true, None::<&str>)?;
            let hide = MenuItem::with_id(app, "hide", "Hide", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &panel, &hud, &hide, &quit])?;

            TrayIconBuilder::with_id("ella-tray")
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("ELLA")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "hide" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.hide();
                        }
                    }
                    "panel" => go(app, "/"),
                    "hud" => go(app, "/hud/"),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        toggle_window(tray.app_handle());
                    }
                })
                .build(app)?;

            Ok(())
        })
        .on_window_event(|window, event| {
            // closing the window hides it: the tray keeps her alive
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building ELLA");

    app.run(|handle, event| {
        // The sidecar must not outlive the window that talks to it.
        if matches!(event, RunEvent::Exit | RunEvent::ExitRequested { .. }) {
            stop_sidecar(handle);
        }
    });
}
