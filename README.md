# Neko Piano 0.3

Ubah rekaman piano solo menjadi potongan audio (*slice*). Setelah itu, setiap tombol keyboard memutar slice berikutnya. Tombol tidak menentukan nada; urutan slice yang menentukan musik. Semua pemrosesan audio berjalan offline, lalu pemutaran berjalan lokal di Linux.

## Status milestone

| Tahap | Isi | Status |
| --- | --- | --- |
| M1 | scaffold, `prepare`, prosedur S, fixture, `edit list`, `edit plot` | selesai; A1–A4, A21 hijau |
| M2 | Engine, audio I/O, resample, mode offline, `edit preview` | selesai; A12–A17, A19, A20 hijau |
| M3 | TriggerLogic, input evdev, mode live, status line, `--debug` | selesai; A8–A11, A18 hijau; tes hardware belum |
| M4 | `merge`, `split`, `nudge`, `threshold`, `.bak`, flag manual | selesai; A5–A7 hijau |
| M5 | kalibrasi 3 rekaman nyata, ukur latensi | **belum** — rekaman nyata belum tersedia; tidak ada default yang diubah |
| M6 | README dan DECISIONS final | selesai |
| M7 | GUI | tidak dibuat (opsional) |

Seluruh tes otomatis yang dapat dijalankan di lingkungan pengembangan lulus: **45 passed**. Tes manual hardware M-1 sampai M-6 belum dijalankan karena lingkungan pengembangan tidak memiliki keyboard, keluaran audio, atau rekaman piano nyata. Mode live sudah diperiksa sampai jalur galat dan `--list-devices`, tetapi belum diuji berbunyi dengan perangkat nyata.

## Prasyarat dan instalasi

Prasyarat: Linux, Python 3.11 atau lebih baru, `ffmpeg`, `yt-dlp`, dan PortAudio (`libportaudio2`). Untuk memasang paket sistem di Ubuntu/Debian:

```bash
sudo apt install ffmpeg libportaudio2 python3-venv python3-dev build-essential
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[plot,dev]"
pip install -U yt-dlp
```

`yt-dlp` adalah program eksternal (tidak termasuk dependensi pip proyek). Jika YouTube berubah dan unduhan gagal, jalankan `yt-dlp -U`. Berkas audio lokal selalu menjadi jalur cadangan.

Paket Python yang dipakai: `numpy`, `scipy`, `librosa`, `soundfile`, `sounddevice`, `evdev`; `matplotlib` opsional untuk `--plot`/`plot`; `pytest` untuk pengujian. `librosa` hanya dimuat oleh `prepare`; jalur edit dan play tidak memuatnya.

Paket rilis tersedia di halaman Releases repo: `nekono-0.3.0-py3-none-any.whl` (pasang dengan `pip install nekono-0.3.0-py3-none-any.whl`) dan `nekono-0.3.0.tar.gz` (sumber).

## Akses keyboard di Linux

`nekono play` membaca event keyboard langsung dari `/dev/input` lewat `evdev`. Pengguna harus berada di grup `input`:

```bash
sudo usermod -aG input $USER
```

**Login ulang** (atau reboot) setelah menjalankan perintah itu agar keanggotaan grup baru berlaku. Tanpa itu, device tidak bisa dibuka dan `nekono` menampilkan galat yang menyarankan pemeriksaan grup `input`. Periksa dengan:

```bash
nekono play --list-devices
```

Perintah itu mencetak nama, path, dan `phys` setiap keyboard yang bisa dibuka. `nekono` tidak mengambil alih (*grab*) keyboard; tombol tetap sampai ke aplikasi lain. Tekan ScrollLock saat ingin mengetik di editor.

## Memulai cepat

```bash
# Berkas lokal: nama folder default = nama berkas
nekono prepare lagu.wav --out songs/lagu --plot

# Link YouTube: sebaiknya tentukan --out
nekono prepare "https://www.youtube.com/watch?v=..." --out songs/lagu

# Lihat slice dan gambar waveform
nekono edit songs/lagu list
nekono edit songs/lagu plot

# Putar dengan keyboard
nekono play songs/lagu
```

Folder lagu berisi `audio.wav` (PCM16 stereo), `song.json` (versi 3), dan `wave.png` bila `--plot` dipakai. Audio sebelum batas aktif pertama dibuang dari slice, dan persis satu gain menormalkan seluruh lagu ke puncak -1 dBFS tanpa normalisasi per slice.

## Referensi perintah

### `nekono prepare`

```bash
nekono prepare <link|file> [--out songs/<nama>] [--start S] [--end E]
               [--hpss] [--plot] [--keep-source] [--set key=value]
```

- `--start S`, `--end E`: potong sumber dalam detik sebelum dianalisis.
- `--hpss`: hitung onset dari komponen perkusif.
- `--plot`: tulis `wave.png` (butuh `matplotlib`).
- `--keep-source`: pertahankan folder sementara berisi sumber/konversi dan cetak lokasinya.
- `--set key=value`: timpa parameter prepare; boleh berulang.

Untuk URL, `yt-dlp` mengunduh audio ke folder sementara, lalu `ffmpeg` mengonversi ke WAV stereo pada `sr`. Untuk berkas lokal, berkas asli tidak diubah.

### `nekono edit`

```bash
nekono edit songs/<nama> <perintah> [--set key=value ...]
```

| Perintah | Aksi |
| --- | --- |
| `list` | cetak `i`, waktu mulai (detik), panjang efektif, `kind` |
| `merge i` | gabung slice `i` dan `i+1`; kandidat batas menjadi nonaktif dan manual |
| `split i T` | tambah batas manual di detik absolut `T`; harus di dalam slice `i` dan ≥ `min_slice_ms` dari kedua tepi |
| `nudge i ±MS` | geser kandidat batas awal slice `i` sebesar `±MS` milidetik; menjadi manual; tidak boleh lebih dekat dari `min_slice_ms` ke kandidat aktif lain |
| `threshold X` | set `threshold`, jalankan prosedur S; kandidat manual tidak disentuh |
| `plot` | tulis `wave.png` |
| `preview [i]` | putar slice berurutan mulai `i` tanpa jeda (butuh `sounddevice`); tambahkan `--render out.wav` untuk menulis WAV tanpa memutar |

Setiap perintah yang mengubah kandidat menjalankan prosedur S, menyalin `song.json` lama ke `song.json.bak` (satu tingkat undo), lalu menulis ulang `song.json`. `edit` memakai `meta.params` dari `song.json`, bukan `config.toml`; `--set` boleh menimpa parameter slice. Untuk perintah baca-saja (`list`, `plot`, `preview`), `--set` hanya membentuk tampilan di memori dan tidak menulis berkas.

### `nekono play` (live)

```bash
nekono play --list-devices
nekono play songs/<nama> [--device SUBSTR] [--exclude SUBSTR ...] [--debug] [--set key=value ...]
```

Tombol apa pun memutar slice berikutnya. Tombol kontrol tidak memutar slice:

| Tombol | Aksi |
| --- | --- |
| ScrollLock | matikan/nyalakan trigger; mengosongkan tombol tertahan dan menghentikan semua suara |
| Home | kembali ke slice pertama (`pointer = 0`) |
| PageUp / PageDown | mundur / maju satu slice |
| End | keluar dari `nekono play` |

Tombol modifier (Ctrl, Shift, Alt, Meta, CapsLock) diabaikan. Tombol auto-repeat diabaikan. Beberapa tombol dalam `chord_window` (default 40 ms) dianggap satu trigger; untuk slice `long`, suara baru mulai memudar setelah semua tombol chord dilepas.

Slice `short` selalu berbunyi sampai `eff_end`, lalu hening. Slice `long` yang ditahan berbunyi penuh sampai `eff_end`; slice `long` yang diketuk berbunyi minimal `min_hold_ms` lalu memudar selama `release_ms`. Setelah `eff_end` tidak ada suara yang lanjut ke slice berikutnya.

`--device SUBSTR` hanya memakai device yang namanya memuat `SUBSTR`; `--exclude SUBSTR` membuang device yang namanya memuat `SUBSTR` (boleh diulang). Pencocokan nama peka huruf besar/kecil. Ini berguna bila ada keyboard virtual yang mengirim ulang tombol yang sama.

Tanpa `--debug`, `nekono` menampilkan status `i/N kind` di satu baris dan memperbaruinya sekitar tiap 100 ms. Dengan `--debug`, `nekono` mencetak satu baris per trigger berisi tombol, `t_event` (waktu kernel), `t_recv` (`time.monotonic()`), dan command, lalu estimasi latensi ke blok audio pertama yang memuat voice, serta jumlah sample yang ter-clip saat keluar. Estimasi latensi memakai jam `outputBufferDacTime` PortAudio dan **bukan** pengganti pengukuran loopback. `SIGINT`/`SIGTERM` juga keluar dengan rapi.

Jika samplerate default device output berbeda dari `sr` lagu, audio di-resample sekali dengan `scipy.signal.resample_poly` dan semua offset slice diskalakan dengan rasio yang sama.

### Mode offline

Mode offline tidak memuat `sounddevice` atau `evdev` dan hasilnya deterministik.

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

`t` dalam detik, `key` adalah kode tombol Linux input (30 = A), `down` `true` untuk tekan dan `false` untuk lepas. Event diterapkan di awal blok yang memuatnya (blok berukuran `blocksize`, pada `sr` lagu). Keluaran berlanjut sampai semua voice selesai, ditambah 0,5 detik hening. Tombol kontrol juga bekerja di skrip; command `quit` (tombol End) mengabaikan event berikutnya.

## Parameter

Semua default ada di `config.toml` dan dapat ditimpa dengan `--set key=value`. Prioritas: default kode < `config.toml` < `--set`. `edit` memakai `meta.params` dari `song.json`, dan `--set` edit hanya boleh menimpa parameter slice.

| Parameter | Default | Satuan | Tahap |
| --- | --- | --- | --- |
| `sr` | 44100 | Hz | prepare |
| `cand_delta` | 0.03 | - | prepare |
| `threshold` | 0.20 | - | prepare, edit |
| `preroll_ms` | 10 | ms | prepare |
| `min_slice_ms` | 80 | ms | prepare, edit |
| `tail_db` | 45 | dB | prepare, edit |
| `tail_floor_db` | -60 | dBFS | prepare, edit |
| `long_ms` | 350 | ms | prepare, edit |
| `long_k` | 2.0 | × median | prepare, edit |
| `chord_window` | 0.040 | s | play |
| `fade_in_ms` | 3 | ms | play |
| `xfade_ms` | 12 | ms | play |
| `release_ms` | 120 | ms | play |
| `tail_fade_ms` | 30 | ms | play |
| `min_hold_ms` | 120 | ms | play |
| `policy` | `cut` | - | play |
| `max_voices` | 8 | - | play |
| `blocksize` | 256 | sample | play |
| `master_gain` | 0.8 | - | play |
| `loop` | false | - | play |

`policy = "cut"` memudarkan semua voice lama saat trigger baru; `"layer"` membiarkan voice `long` yang masih ditahan dan memudarkan voice lain.

**Penting:** semua default prepare dan play adalah titik awal dan belum dikalibrasi pada rekaman piano nyata (M5 belum dijalankan). Jangan menganggap nilai ini optimal untuk semua jenis lagu; setel per lagu dengan `--set`.

## Format `song.json`

```json
{
  "version": 3,
  "sr": 44100,
  "meta": {
    "source": "lagu.wav",
    "created": "2026-12-15T10:00:00Z",
    "params": {
      "threshold": 0.2, "min_slice_ms": 80, "tail_db": 45,
      "tail_floor_db": -60, "long_ms": 350, "long_k": 2.0
    }
  },
  "candidates": [
    {"t": 1095, "strength": 0.25, "active": true, "manual": false},
    {"t": 21575, "strength": 0.0, "active": false, "manual": true}
  ],
  "slices": [
    {"i": 0, "start": 1095, "end": 21575, "eff_end": 21575, "kind": "short"}
  ]
}
```

Satuan `t`, `start`, `end`, `eff_end` adalah sample pada `sr`. `candidates` adalah sumber kebenaran; `slices` selalu diturunkan ulang lewat prosedur S (aktivitas otomatis dari `threshold`, aturan jarak minimum, `eff_end` dari RMS 10 ms, dan `kind` dari ambang panjang relatif median). Kandidat `manual` tidak diubah oleh `threshold`.

RMS 10 ms dihitung dari mono mix rata-rata kanal, dalam dBFS. Batas `eff_end` adalah akhir frame terakhir yang RMS-nya ≥ `max(peak_dB - tail_db, tail_floor_db)`, minimal akhir frame puncak. Setelah `eff_end` hanya ada hening.

## Pengujian

```bash
pytest -q
```

Tes otomatis memakai fixture sintetis di `tests/fixtures/gen.py`: pluck sinus berpeluruhan, nada panjang ≥ 2 detik di antara pluck, akord tiga sinus, derau -45 dBFS selama 0,3 detik, dan lagu lambat berslice sekitar 1 detik. Cakupan:

- A1–A4: `prepare` dan prosedur S pada fixture.
- A5–A7: merge/split/threshold, edit tanpa `librosa`, pembentukan `.bak`.
- A8–A11, A18: TriggerLogic, chord window, modifier, tombol kontrol, `resync`, ScrollLock.
- A12–A17, A19: voice Engine, fade, `MIN_HOLD`, chord release, cut vs layer, klik, `max_voices`.
- A20: resample 44100→48000.
- A21: prioritas config dan kode keluar.

Tes ujung-ke-ujung `prepare` dan `plot` dilewati otomatis bila `ffmpeg` atau `matplotlib` tidak terpasang.

### Tes manual hardware yang belum dijalankan

| No | Tes | Status |
| --- | --- | --- |
| M-1 | `edit preview` pada rekaman nyata tidak memotong patah di tengah nada dan tidak menggabungkan dua nada secara sistematis | belum — butuh rekaman nyata |
| M-2 | ketuk 10×/detik selama 30 detik tanpa dropout/klik | belum — butuh keyboard dan audio device |
| M-3 | dua device mengirim tombol sama tidak menggandakan trigger (`--exclude`/chord window) | belum — butuh device |
| M-4 | ukur latensi dengan loopback (target ≤ 30 ms, batas ≤ 50 ms di PipeWire/Pulse) | belum — butuh loopback |
| M-5 | ScrollLock dimatikan lalu mengetik di editor: tidak ada suara, ketikan normal | belum — butuh hardware |
| M-6 | device nyata 48000 Hz: pitch dan tempo benar | belum — butuh hardware |

M5 (kalibrasi tiga rekaman nyata: lambat, cepat, berpedal) belum dijalankan karena rekaman belum diberikan. Tidak ada nilai default yang diubah tanpa bukti uji tersebut.

## Pemecahan masalah

- **`nekono: file audio tidak ditemukan`** — periksa jalur berkas; untuk URL periksa koneksi dan coba `yt-dlp -U`.
- **`nekono: tidak ada batas aktif; turunkan threshold`** — turunkan `threshold` dengan `--set threshold=0.15` saat `prepare`, atau pakai `edit ... threshold 0.15`.
- **`nekono: ffmpeg tidak ditemukan`** / **`yt-dlp tidak ditemukan`** — pasang programnya dan pastikan ada di `PATH`.
- **`nekono: yt-dlp gagal`** / **`ffmpeg gagal`** — perbarui `yt-dlp`; untuk berkas lokal periksa apakah berkas benar-benar audio. Pesan galat memuat baris terakhir dari program.
- **`nekono: tidak ada device keyboard yang bisa dibuka...`** — jalankan `sudo usermod -aG input $USER`, lalu **login ulang**. Periksa `nekono play --list-devices`.
- **`nekono: slices kosong...`** — folder lagu tidak punya slice aktif; jalankan `prepare` ulang atau perbaiki dengan `edit threshold`.
- **`nekono: song.json rusak...` / `versi tidak dikenal`** — `song.json` tidak valid atau bukan versi 3. Pulihkan dari `song.json.bak` bila ada.
- **Tidak ada suara di mode live** — periksa device output default, izin audio, dan jalankan `nekono play --debug` untuk melihat apakah trigger masuk dan berapa estimasi latensi.
- **Tombol ganda saat ada keyboard virtual** — pakai `--exclude SUBSTR` atau perbesar `chord_window`.
- **Sudah menekan ScrollLock tetapi masih ada suara** — semua voice langsung dijadwalkan fade selama `release_ms`; tunggu satu `release_ms` atau periksa `--debug`.
- **`matplotlib tidak tersedia`** — pasang extra plot: `pip install -e ".[plot]"`.
- **`sounddevice`/PortAudio tidak ditemukan`** — pasang `libportaudio2`; di beberapa distro nama paketnya `portaudio19-dev`.

## Batasan dan risiko yang diketahui

- Tanpa grab keyboard, tombol tetap diteruskan ke aplikasi lain. Matikan trigger dengan ScrollLock saat mengetik.
- Input global di Wayland tetap lewat `/dev/input` (`evdev`), bukan `pynput`.
- Onset bisa meleset pada legato, pedal, atau arpeggio rapat. Gunakan `threshold`, `--hpss`, dan perintah `edit`.
- Bass yang tertahan di bawah nada lain tidak bisa dipertahankan sebagai lapisan terpisah; slice mengikuti onset berikutnya.
- Slice dipotong dari rekaman utuh, jadi ekor nada lama bisa terdengar di awal slice baru saat mengetuk lebih cepat dari tempo asli; `policy = "cut"` memudarkan ekor voice lama.
- Audio unduhan YouTube hanya untuk penggunaan pribadi; jangan mendistribusikan folder `songs/` berisi audio berhak cipta.
- `ffmpeg` dan `yt-dlp` adalah dependensi eksternal yang bisa berubah; berkas lokal adalah jalur cadangan.
- Target latensi ≤ 30 ms (batas ≤ 50 ms) di PipeWire/Pulse dan ≤ 20 ms hanya dengan ALSA langsung/JACK belum diukur pada perangkat nyata.

## Lisensi

Proyek ini memakai [PolyForm Noncommercial License 1.0.0](LICENSE). Anda bebas memakai, mengubah, dan membagikan perangkat lunak ini untuk keperluan non-komersial. Penggunaan komersial tidak diizinkan.

Required Notice: Copyright (c) 2026 asyadil (https://github.com/asyadil)
