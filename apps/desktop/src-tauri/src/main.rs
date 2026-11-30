//! Anvesha's desktop app: a native window onto an Anvesha server (local or hosted).
//!
//! The app bundles one small start page that asks for the server's address. After that,
//! the window shows the server's web app directly, so the desktop app is always exactly as
//! up to date as the server. Pages from the server get no access to the desktop (see
//! capabilities/default.json); links to other sites open in the system browser.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::menu::{MenuBuilder, MenuItemBuilder, PredefinedMenuItem, SubmenuBuilder};
use tauri::{AppHandle, Manager, State, WebviewUrl, WebviewWindowBuilder};
use url::Url;

const MAIN: &str = "main";
const CONFIG_FILE: &str = "server.json";

#[derive(Default)]
struct ServerState(Mutex<Option<Url>>);

#[derive(Serialize, Deserialize)]
struct SavedConfig {
    server: String,
}

fn config_path(app: &AppHandle) -> Option<PathBuf> {
    app.path()
        .app_config_dir()
        .ok()
        .map(|dir| dir.join(CONFIG_FILE))
}

fn load_server(app: &AppHandle) -> Option<Url> {
    let text = fs::read_to_string(config_path(app)?).ok()?;
    let saved: SavedConfig = serde_json::from_str(&text).ok()?;
    parse_server(&saved.server).ok()
}

/// Accept "localhost:3000" or "https://anvesha.example.org/"; only http(s), no credentials.
fn parse_server(input: &str) -> Result<Url, String> {
    let trimmed = input.trim();
    let with_scheme = if trimmed.contains("://") {
        trimmed.to_string()
    } else {
        format!("http://{trimmed}")
    };
    let mut url =
        Url::parse(&with_scheme).map_err(|_| "That isn't a valid address.".to_string())?;
    if !matches!(url.scheme(), "http" | "https") {
        return Err("The address must start with http:// or https://.".into());
    }
    if url.host_str().is_none() {
        return Err("The address needs a host name.".into());
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err("Don't put a user name or password in the address.".into());
    }
    url.set_query(None);
    url.set_fragment(None);
    Ok(url)
}

/// The bundled start page, which may call the commands below.
fn is_local(url: &Url) -> bool {
    url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost")
}

fn start_page(change: bool) -> Url {
    #[cfg(any(windows, target_os = "android"))]
    let base = "http://tauri.localhost/index.html";
    #[cfg(not(any(windows, target_os = "android")))]
    let base = "tauri://localhost/index.html";
    let mut url = Url::parse(base).expect("valid start page URL");
    if change {
        url.set_query(Some("change=1"));
    }
    url
}

#[tauri::command]
fn get_server(state: State<'_, ServerState>) -> Option<String> {
    state.0.lock().ok()?.as_ref().map(Url::to_string)
}

/// Save the server's address and open it in the main window.
#[tauri::command]
fn connect(app: AppHandle, state: State<'_, ServerState>, address: String) -> Result<(), String> {
    let url = parse_server(&address)?;
    if let Some(path) = config_path(&app) {
        if let Some(dir) = path.parent() {
            fs::create_dir_all(dir).map_err(|e| format!("Couldn't save the address: {e}"))?;
        }
        let text = serde_json::to_string_pretty(&SavedConfig {
            server: url.to_string(),
        })
        .map_err(|e| e.to_string())?;
        fs::write(&path, text).map_err(|e| format!("Couldn't save the address: {e}"))?;
    }
    *state.0.lock().map_err(|_| "Internal error".to_string())? = Some(url.clone());
    let window = app
        .get_webview_window(MAIN)
        .ok_or_else(|| "The window is gone.".to_string())?;
    window.navigate(url).map_err(|e| e.to_string())
}

fn open_window(app: &AppHandle, server: Option<Url>) -> tauri::Result<()> {
    let target = match &server {
        Some(url) => WebviewUrl::External(url.clone()),
        None => WebviewUrl::App("index.html".into()),
    };
    let handle = app.clone();
    WebviewWindowBuilder::new(app, MAIN, target)
        .title("Anvesha")
        .inner_size(1360.0, 900.0)
        .min_inner_size(720.0, 520.0)
        .on_navigation(move |url| {
            if is_local(url) || matches!(url.scheme(), "about" | "blob" | "data") {
                return true;
            }
            let server = handle
                .state::<ServerState>()
                .0
                .lock()
                .ok()
                .and_then(|s| s.clone());
            if server.is_some_and(|s| s.origin() == url.origin()) {
                return true;
            }
            // Sources, citations and sign-in providers open in the user's own browser.
            if matches!(url.scheme(), "http" | "https" | "mailto") {
                let _ = tauri_plugin_opener::open_url(url.as_str(), None::<&str>);
            }
            false
        })
        .build()?;
    Ok(())
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .manage(ServerState::default())
        .invoke_handler(tauri::generate_handler![get_server, connect])
        .setup(|app| {
            let handle = app.handle().clone();
            let server = load_server(&handle);
            *app.state::<ServerState>().0.lock().expect("state lock") = server.clone();

            let change = MenuItemBuilder::with_id("change-server", "Change server…").build(app)?;
            let reload = MenuItemBuilder::with_id("reload", "Reload")
                .accelerator("CmdOrCtrl+R")
                .build(app)?;
            let print = MenuItemBuilder::with_id("print", "Print or save as PDF…")
                .accelerator("CmdOrCtrl+P")
                .build(app)?;
            let file = SubmenuBuilder::new(app, "Anvesha")
                .items(&[&change, &reload, &print])
                .separator()
                .item(&PredefinedMenuItem::quit(app, None)?)
                .build()?;
            let edit = SubmenuBuilder::new(app, "Edit")
                .undo()
                .redo()
                .separator()
                .cut()
                .copy()
                .paste()
                .select_all()
                .build()?;
            app.set_menu(MenuBuilder::new(app).items(&[&file, &edit]).build()?)?;
            app.on_menu_event(|app, event| {
                let Some(window) = app.get_webview_window(MAIN) else {
                    return;
                };
                match event.id().as_ref() {
                    "change-server" => {
                        let _ = window.navigate(start_page(true));
                    }
                    "reload" => {
                        let _ = window.eval("window.location.reload()");
                    }
                    "print" => {
                        let _ = window.print();
                    }
                    _ => {}
                }
            });

            open_window(&handle, server)?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running the Anvesha desktop app");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn server_addresses() {
        assert_eq!(
            parse_server("localhost:3000").unwrap().as_str(),
            "http://localhost:3000/"
        );
        assert_eq!(
            parse_server(" https://a.example/app?x=1#y ")
                .unwrap()
                .as_str(),
            "https://a.example/app"
        );
        assert!(parse_server("file:///etc/passwd").is_err());
        assert!(parse_server("javascript:alert(1)").is_err());
        assert!(parse_server("https://user:pw@a.example").is_err());
    }

    #[test]
    fn local_pages() {
        assert!(is_local(
            &Url::parse("tauri://localhost/index.html").unwrap()
        ));
        assert!(is_local(
            &Url::parse("http://tauri.localhost/index.html").unwrap()
        ));
        assert!(!is_local(&Url::parse("http://localhost:3000/").unwrap()));
        assert_eq!(start_page(true).query(), Some("change=1"));
    }
}
