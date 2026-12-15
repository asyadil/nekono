# DECISIONS

Catatan keputusan untuk hal yang ambigu atau tidak ditentukan spek. Format: keputusan, alasan satu baris.

## Milestone 1 (M1)

- `meta.params` di `song.json` hanya berisi enam parameter S: `threshold`, `min_slice_ms`, `tail_db`, `tail_floor_db`, `long_ms`, `long_k`; mengikuti contoh format bagian 6, sedangkan parameter analisis prepare tetap memakai default/`config.toml` saat prepare.
- `sr` di `song.json` adalah samplerate audio; `build()` menerima `sr` terpisah dan tidak membaca `meta.params`.
- Batas `MIN_SLICE_MS` ke sample memakai pembulatan terdekat (`round(ms * sr / 1000)`), dan perbandingan S2 memakai `< MIN_SLICE_MS`; jarak yang sama dengan batas tidak dianggap bentrok.
- RMS S4 dihitung per frame 10 ms yang tidak tumpang tindih dan dimulai dari `start` slice (bukan grid global lagu), agar ekor slice tidak terpengaruh energi slice sebelumnya; frame terakhir parsial tetap dihitung.
- `LONG_THRESH` dibandingkan dalam sample pecahan (`long_ms * sr / 1000` dan `long_k * median`), tanpa pembulatan; slice `long` bila `L >= LONG_THRESH`.
- Nama folder default prepare: nama berkas tanpa ekstensi untuk berkas lokal, dan `song` untuk URL YouTube (disarankan memakai `--out` untuk URL).
- `ffmpeg` dijalankan dengan `-ss`/`-to` sebagai opsi input sebelum `-i` agar `--start`/`--end` memotong sumber secara akurat; urutan opsi lain mengikuti bagian 8.
- Peak picking memakai `pre_max=3, post_max=3, pre_avg=3, post_avg=3, delta=CAND_DELTA, wait=2` frame (wait masih ≤ 2 frame sesuai spek); nilai 1 membuat `librosa` hanya membandingkan satu sisi dan melewatkan puncak dua frame.
- Kandidat hasil beberapa puncak yang mundur ke sample yang sama digabung dengan mengambil strength terbesar; sample dibatasi ke `len(audio)-1` agar slice terakhir punya panjang.
- `meta.created` memakai UTC berformat `YYYY-MM-DDTHH:MM:SSZ`; `meta.source` berisi sumber asli yang diberikan pengguna.
- `prepare` menolak audio hening sebagai galat (tidak ada nada untuk dianalisis).
- `librosa` diimpor hanya di `prepare.py`; `cli.py` memuat modul perintah secara malas agar jalur edit/play tidak memuat librosa.
- Skrip event offline: urutan event dalam satu blok mengikuti urutan berkas; event dengan `t` di luar jangkauan wajar ditolak.

## Milestone 2 (M2)

- Voice dianggap "non-fading" untuk batas `max_voices` bila `forced is None` dan `release_start is None` (masih ditahan penuh); voice yang sudah dijadwalkan fade keluar tidak dihitung, sehingga jumlah voice yang benar-benar ditahan tidak pernah melebihi `max_voices`.
- Sebelum voice baru dibuat, kelebihan voice non-fading di-fade paksa XFADE mulai dari umur sekarang; jumlah yang di-fade = `len(non-fading) - max_voices + 1`, sehingga setelah voice baru masuk jumlahnya tepat `max_voices`.
- Fade paksa yang baru hanya menggantikan fade paksa lama bila waktu berakhirnya lebih awal; jika sama, yang lama dipertahankan.
- `fade_in(a) = min(1, a/FADE_IN)`; dengan `fade_in_ms=0` faktor fade-in bernilai 1. `TAIL_FADE_MS=0` berarti tanpa tail fade, voice berakhir di `eff_end`.
- "Envelope fade-out mencapai 0" diperiksa dari `min(release_env, tail_env, forced_env)`; sample dengan envelope 0 tidak dirender dan voice langsung `done`.
- Buffer keluaran Engine dialokasikan sekali di konstruktor dengan ukuran `blocksize`; `process(frames)` menerima `frames <= blocksize` dan mengembalikan view buffer yang sama.
- Engine menyimpan `last_started` (daftar `(vid, key)` yang mulai pada blok berjalan) dan `clip_count` untuk log debug; keduanya tidak mengubah perilaku audio.
- `process` menguras antrean di awal blok; semua command dalam antrean diterapkan berurutan pada umur voice saat itu juga (tidak ada pemecahan blok).
- Resample memakai `scipy.signal.resample_poly` dengan rasio `dst/src` yang disederhanakan; offset slice dibulatkan ke sample terdekat dan `end` slice terakhir diset ke panjang audio hasil resample agar tetap menutup seluruh audio (selisih maksimal 1 sample dari rasio murni).
- Mode offline: event dipetakan ke blok dengan `floor(t * sr / blocksize)`, diurutkan stabil menurut `(t, urutan berkas)`, dan diterapkan di awal blok. Fase 1 menjalankan semua blok sampai event terakhir, fase 2 menunggu semua voice selesai, fase 3 menambah `ceil(0.5*sr/blocksize)` blok hening.
- Jika skrip memuat command `quit` (tombol End), event berikutnya diabaikan; voice yang sudah berbunyi tetap ditunggu selesai dan tail 0.5 s tetap ditambahkan.
- Render offline ditulis sebagai WAV PCM16; `edit preview --render` menulis gabungan mentah `audio[start:eff_end]` per slice (tanpa fade tambahan) sebagai PCM16.
- `edit preview` tanpa `--render` memakai `sounddevice.play(..., blocking=True)`; `--render` tidak menyentuh sounddevice.

## Milestone 3 (M3)

- Device keyboard = device yang capabilities `EV_KEY`-nya memuat `KEY_A` (kode 30); filter `--device`/`--exclude` memakai substring yang peka huruf besar/kecil (persis "memuat SUBSTR").
- `--list-devices` membuka device untuk membaca capabilities, mencetak `nama<TAB>path<TAB>phys`, lalu menutupnya; jika tidak ada yang cocok/terbuka ia mencetak pesan dan keluar dengan kode 0. Mode live tanpa device yang bisa dibuka adalah galat kode 1 dengan saran grup `input` dan login ulang.
