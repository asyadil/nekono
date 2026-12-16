# Neko Piano

Ubah rekaman piano solo menjadi potongan audio (*slice*). Setelah itu, setiap tombol keyboard memutar slice berikutnya. Tombol tidak menentukan nada; urutan slice yang menentukan musik.

Semua pemrosesan audio berjalan offline. Pemutaran berjalan lokal di Linux dan membaca keyboard langsung dari `/dev/input` tanpa mengambil alih (*grab*) keyboard.

## Fitur

- `prepare`: ubah berkas audio lokal atau link YouTube menjadi folder lagu berisi slice piano.
- `edit`: sunting batas slice secara manual (`merge`, `split`, `nudge`, `threshold`), lihat daftar slice, gambar waveform, dan dengarkan pratinjau.
- `play`: putar slice berikutnya dengan tombol keyboard apa pun; tersedia mode live dan mode offline deterministik untuk menulis WAV.
- `serve`: jalankan helper lokal di `127.0.0.1` untuk web app; mengambil audio YouTube lewat `yt-dlp` (bisa memakai cookie login browser) dan bisa sekaligus menyajikan web app.
- Tombol kontrol: ScrollLock (jeda trigger), Home (kembali ke slice pertama), PageUp/PageDown (mundur/maju satu slice), End (keluar).
- Fade in, crossfade, dan release yang halus; suara panjang (`long`) dapat ditahan dan memudar setelah tombol dilepas.
- Deteksi piano otomatis: intro dan outro yang bukan piano dipotong, lalu audio yang bukan piano ditolak.

## Versi web (PWA) dan aplikasi Tauri

Selain CLI Python, proyek ini punya versi web di folder `web/` yang berjalan sepenuhnya di browser (tanpa server): unggah berkas audio atau tempel link YouTube, analisis, sunting slice, dan mainkan dengan keyboard atau ketuk tutup piano di layar. Versi web bisa dipasang sebagai PWA di Android, Windows, dan macOS.

Coba langsung di browser: https://asyadil.github.io/nekono/

Aplikasi desktop dan Android memakai UI web yang sama lewat Tauri 2 (Rust), ada di `web/src-tauri/`. Lihat `web/src-tauri/README.md` untuk cara build.

- Analisis di web memakai pendekatan yang sama dengan CLI (STFT, onset envelope, prosedur slicing S1-S5), tetapi hasilnya bisa sedikit berbeda dari versi Python.
- Link YouTube di web: saat pertama kali memakai link YouTube, muncul pop-up izin yang menjelaskan sumber audio dan meminta izin. Kalau helper lokal `nekono serve` berjalan di komputer yang sama, web app memanggil helper itu di latar belakang (`http://127.0.0.1:8765/api/youtube`, tanpa membuka tab baru) dan audio diambil oleh `yt-dlp`, termasuk dengan cookie login YouTube dari browser (`--cookies-from-browser`). Tanpa helper, info dan URL audio diambil dari API internal YouTube (InnerTube) di dalam iframe sandbox, lalu audio diunduh per potongan 1 MB lewat proksi publik gratis `proxy.cors.dev` karena browser memblokir unduhan langsung dari `googlevideo.com`. Batas: video maksimal 15 menit, butuh internet, dan tanpa helper audio melewati pihak ketiga tersebut. Di ponsel, versi web tetap bisa dipakai untuk berkas lokal dan link YouTube lewat mode browser, tetapi helper lokal tidak bisa berjalan di ponsel.
- Deteksi piano otomatis juga berlaku untuk audio dari link YouTube: bagian non-piano dipotong, audio non-piano ditolak.
- Di web, tombol keyboard hanya terbaca saat jendela aplikasi aktif.

## Prasyarat

- Linux, Python 3.11 atau lebih baru
- `ffmpeg` dan `yt-dlp` (program terpisah, harus ada di `PATH`)
- PortAudio (`libportaudio2`)
- Keanggotaan grup `input` untuk membaca keyboard

Di Ubuntu/Debian:

```bash
sudo apt install ffmpeg libportaudio2 python3-venv python3-dev build-essential
sudo usermod -aG input $USER
```

**Login ulang** setelah menambahkan grup `input`, lalu periksa:

```bash
nekono play --list-devices
```

## Instalasi

Dari paket rilis di halaman [Releases](https://github.com/asyadil/nekono/releases):

```bash
pip install nekono-0.3.0-py3-none-any.whl
pip install -U yt-dlp
```

Dari sumber:

```bash
git clone https://github.com/asyadil/nekono.git
cd nekono
python3 -m venv .venv
source .venv/bin/activate
pip install ".[plot]"
pip install -U yt-dlp
```

`matplotlib` hanya dibutuhkan untuk `--plot` dan `edit plot`.

## Penggunaan

### 1. Siapkan lagu

```bash
# Berkas lokal
nekono prepare lagu.wav --out songs/lagu --plot

# Link YouTube
nekono prepare "https://www.youtube.com/watch?v=..." --out songs/lagu
```

Hasilnya folder `songs/lagu/` berisi `audio.wav`, `song.json`, dan `wave.png` bila `--plot` dipakai.

Opsi berguna:

| Opsi | Keterangan |
| --- | --- |
| `--start S`, `--end E` | potong sumber dalam detik sebelum dianalisis |
| `--hpss` | hitung onset dari komponen perkusif |
| `--plot` | tulis `wave.png` |
| `--keep-source` | simpan berkas sementara |
| `--set key=value` | timpa parameter (boleh berulang) |

### 2. Sunting slice

```bash
nekono edit songs/lagu list
nekono edit songs/lagu plot
nekono edit songs/lagu preview 0
nekono edit songs/lagu preview 0 --render preview.wav
```

| Perintah | Aksi |
| --- | --- |
| `list` | cetak indeks, waktu mulai, panjang efektif, dan jenis slice |
| `merge i` | gabung slice `i` dan `i+1` |
| `split i T` | tambah batas manual pada detik `T` di dalam slice `i` |
| `nudge i ±MS` | geser batas awal slice `i` sebesar `±MS` milidetik |
| `threshold X` | ubah `threshold` lalu hitung ulang slice |
| `plot` | tulis `wave.png` |
| `preview [i]` | putar slice mulai `i` tanpa jeda; `--render out.wav` menulis WAV |

Setiap perintah yang mengubah slice menyimpan cadangan sebelumnya ke `song.json.bak`.

### 3. Putar dengan keyboard

```bash
nekono play songs/lagu
nekono play songs/lagu --debug
```

Semua tombol keyboard memutar slice berikutnya, kecuali tombol kontrol:

| Tombol | Aksi |
| --- | --- |
| ScrollLock | matikan/nyalakan trigger dan hentikan semua suara |
| Home | kembali ke slice pertama |
| PageUp / PageDown | mundur / maju satu slice |
| End | keluar |

Tombol modifier dan auto-repeat diabaikan. Beberapa tombol yang ditekan dalam `chord_window` (default 40 ms) dihitung satu trigger.

Slice `short` berbunyi sampai `eff_end`. Slice `long` yang ditahan berbunyi penuh; slice `long` yang diketuk berbunyi minimal `min_hold_ms` lalu memudar selama `release_ms`.

Filter device:

```bash
nekono play --list-devices
nekono play songs/lagu --device SUBSTR --exclude SUBSTR
```

### Mode offline

Mode offline tidak memuat `sounddevice` atau `evdev`; hasilnya deterministik.

```bash
nekono play songs/lagu --script events.json --render out.wav
```

Format `events.json`:

```json
[
  {"t": 0.35, "key": 30, "down": true},
  {"t": 0.40, "key": 30, "down": false}
]
```

`t` dalam detik, `key` adalah kode tombol Linux (30 = A), `down` `true` untuk tekan dan `false` untuk lepas.

### 4. Helper lokal untuk web (opsional, untuk link YouTube + akun login)

Browser tidak bisa membaca cookie YouTube dan tidak boleh mengirim header yang diminta YouTube. Karena itu web app bisa memakai helper kecil di komputer sendiri (`nekono serve`). Helper ini hanya mendengarkan di `127.0.0.1` (tidak bisa diakses dari jaringan lain) dan hanya menerima permintaan dari `https://asyadil.github.io` serta `localhost`/`127.0.0.1`.

```bash
pip install -U yt-dlp
nekono serve --cookies-from-browser chrome
```

Biarkan terminal itu berjalan di latar belakang, lalu buka (atau pakai tab yang sudah terbuka) https://asyadil.github.io/nekono/. Klik **Ambil dari YouTube**, lalu pilih **Izinkan helper**. Helper dipanggil di latar belakang oleh halaman itu; tidak ada tab baru yang dibuka. Login dulu ke YouTube di browser tersebut; `--cookies-from-browser` menerima `chrome`, `firefox`, `edge`, `brave`, `chromium`, `opera`, `vivaldi`, atau `safari`. Bisa juga memakai berkas cookie: `--cookies cookies.txt`.

- Chrome/Edge 142+: browser meminta izin **Local Network Access**; pilih izinkan (pop-up Nekono sudah menjelaskan ini sebelumnya).
- Firefox: langsung diizinkan.
- Safari: memblokir permintaan HTTP ke `127.0.0.1` dari halaman HTTPS, jadi helper tidak bisa dipanggil dari GitHub Pages. Untuk Safari, buka `http://127.0.0.1:8765/` di tab yang sama (helper sekaligus menyajikan `web/dist` bila ada, satu asal dengan helper).
- Ponsel: helper lokal tidak bisa berjalan di ponsel. Versi web di ponsel memakai mode browser (proksi `cors.dev`) untuk link YouTube.

Opsi lain: `--port 8765` (ganti port), `--web-dir web/dist` (folder web yang disajikan), `--quiet` (tanpa log).

## Konfigurasi

Semua default ada di `config.toml` dan dapat ditimpa dengan `--set key=value`. Prioritas: default kode < `config.toml` < `--set`.

| Parameter | Default | Tahap |
| --- | --- | --- |
| `sr` | 44100 | prepare |
| `cand_delta` | 0.03 | prepare |
| `threshold` | 0.20 | prepare, edit |
| `preroll_ms` | 10 | prepare |
| `min_slice_ms` | 80 | prepare, edit |
| `tail_db` | 45 | prepare, edit |
| `tail_floor_db` | -60 | prepare, edit |
| `long_ms` | 350 | prepare, edit |
| `long_k` | 2.0 | prepare, edit |
| `chord_window` | 0.040 | play |
| `fade_in_ms` | 3 | play |
| `xfade_ms` | 12 | play |
| `release_ms` | 120 | play |
| `tail_fade_ms` | 30 | play |
| `min_hold_ms` | 120 | play |
| `policy` | `cut` | play |
| `max_voices` | 8 | play |
| `blocksize` | 256 | play |
| `master_gain` | 0.8 | play |
| `loop` | false | play |

`policy = "cut"` memudarkan semua suara lama saat trigger baru; `"layer"` membiarkan suara `long` yang masih ditahan dan memudarkan suara lain.

`edit` memakai parameter yang tersimpan di `song.json`, bukan `config.toml`.

## Format lagu

Folder lagu berisi:

- `audio.wav`: PCM16 stereo pada `sr`.
- `song.json`: versi 3, berisi `sr`, `meta` (sumber, waktu, parameter), `candidates`, dan `slices`.
- `wave.png`: opsional.

Satuan waktu di `song.json` adalah sample. `candidates` menyimpan posisi dan kekuatan onset; `slices` diturunkan darinya. Semua audio dinormalkan dengan satu gain ke puncak -1 dBFS.

## Catatan dan batasan

- Tanpa grab keyboard, tombol tetap sampai ke aplikasi lain. Matikan trigger dengan ScrollLock saat mengetik.
- Input global di Wayland tetap lewat `/dev/input` (`evdev`).
- Onset dapat meleset pada legato, pedal, atau arpeggio rapat; gunakan `threshold`, `--hpss`, dan perintah `edit`.
- Audio sebelum batas aktif pertama dibuang.
- Audio unduhan YouTube hanya untuk penggunaan pribadi; jangan mendistribusikan folder `songs/` berisi audio berhak cipta.
- `ffmpeg` dan `yt-dlp` adalah program eksternal; berkas audio lokal selalu dapat dipakai.

## Lisensi

Proyek ini memakai [PolyForm Noncommercial License 1.0.0](LICENSE). Anda bebas memakai, mengubah, dan membagikan perangkat lunak ini untuk keperluan non-komersial. Penggunaan komersial tidak diizinkan.

Required Notice: Copyright (c) 2026 asyadil (https://github.com/asyadil)
