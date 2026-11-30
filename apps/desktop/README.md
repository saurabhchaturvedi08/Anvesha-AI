# Anvesha desktop app

A native window (Windows, macOS, Linux) onto an Anvesha server, built with [Tauri 2](https://tauri.app). It doesn't contain its own copy of the app: it shows your server's web app, so it is always exactly as up to date as the server.

- On first launch it asks for the server's address: `http://localhost:3000` for `docker compose up` on the same computer, or your team's hosted address. Change it later from **Anvesha → Change server…**.
- Pages from the server get **no access to the computer**. Only the bundled start page may call the app (to save the address), set in [`capabilities/default.json`](src-tauri/capabilities/default.json).
- Links to other sites (sources, citations, sign-in providers) open in your default browser. Downloads (Word, BibTeX, ...) and **Print or save as PDF** (Ctrl/Cmd+P) work as they do in a browser.

## Build

Requirements: [Rust](https://rustup.rs) 1.77 or newer, the [Tauri prerequisites](https://tauri.app/start/prerequisites/) for your OS (WebView2 is built into Windows 10 and 11; Linux needs `libwebkit2gtk-4.1-dev` and friends), and the Tauri CLI:

```bash
cargo install tauri-cli --version "^2" --locked
```

Then, from `apps/desktop/src-tauri`:

```bash
cargo tauri dev      # run it
cargo tauri build    # installers in target/release/bundle (MSI/NSIS, DMG/app, deb/rpm/AppImage)
cargo test           # address parsing and navigation rules
```

The repository has only the Windows icon (`icons/icon.ico`). Before building for macOS or Linux, generate the full set from a 1024×1024 PNG with `cargo tauri icon path/to/icon.png`, and list the new files under `bundle.icon` in `tauri.conf.json`.

The address is saved as `server.json` in the app's config folder (for example `%APPDATA%\org.anvesha.desktop` on Windows).
