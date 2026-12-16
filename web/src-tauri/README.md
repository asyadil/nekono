# Neko Piano — aplikasi Tauri

Kerangka aplikasi Rust (Tauri 2) yang memakai UI web yang sama dengan PWA di folder `web/`.

## Prasyarat

- Rust (stable) dan Cargo: https://rustup.rs
- Node.js 20+ dan npm
- Linux: `libwebkit2gtk-4.1-dev`, `libgtk-3-dev`, `libayatana-appindicator3-dev`, `librsvg2-dev`, `build-essential`
- Windows: Microsoft C++ Build Tools dan WebView2
- macOS: Xcode Command Line Tools
- Android: Android Studio, Android SDK + NDK, dan `cargo install tauri-cli --version "^2"`

## Menjalankan

```bash
cd web
npm install
npm run icons   # membuat src-tauri/icons dari public/icon.svg
npm run tauri dev
```

## Membangun paket

```bash
npm run tauri build
```

Hasil build ada di `src-tauri/target/release/bundle/`.

## Android

```bash
npm run tauri android init
npm run tauri android dev
npm run tauri android build
```

Ikon Android dan proyek native dibuat oleh perintah `init` di atas.
