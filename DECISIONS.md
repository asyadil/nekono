# DECISIONS

Keputusan untuk hal yang ambigu atau tidak ditentukan spek. Format: keputusan, alasan satu baris.

## Milestone 1 (M1)

- `meta.params` di `song.json` hanya berisi enam parameter S: `threshold`, `min_slice_ms`, `tail_db`, `tail_floor_db`, `long_ms`, `long_k` (contoh bagian 6); parameter analisis prepare tetap dari default/`config.toml`.
- `sr` di `song.json` adalah samplerate audio; `build()` menerima `sr` terpisah dan tidak membaca `meta.params`.
- Batas `MIN_SLICE_MS` memakai pembulatan terdekat (`round(ms * sr / 1000)`); S2 memakai `< MIN_SLICE_MS`, jadi jarak sama dengan batas tidak bentrok.
- RMS S4 per frame 10 ms tidak tumpang tindih mulai dari `start` slice agar ekor tidak terpengaruh energi slice sebelumnya; frame terakhir parsial tetap dihitung.
- `LONG_THRESH` dibandingkan dalam sample pecahan (`long_ms * sr / 1000`, `long_k * median`); slice `long` bila `L >= LONG_THRESH`.
- Folder default prepare: nama berkas tanpa ekstensi untuk berkas lokal, `song` untuk URL YouTube (disarankan `--out`).
- `ffmpeg` memakai `-ss`/`-to` sebagai opsi input sebelum `-i` agar `--start`/`--end` akurat; urutan opsi lain mengikuti bagian 8.
- Peak picking: `pre_max=3, post_max=3, pre_avg=3, post_avg=3, delta=CAND_DELTA, wait=2` frame (wait ≤ 2 sesuai spek); nilai 1 melewatkan puncak dua frame.
- Puncak yang mundur ke sample sama digabung dengan strength terbesar; sample dibatasi ke `len(audio)-1` agar slice terakhir punya panjang.
- `meta.created` memakai UTC `YYYY-MM-DDTHH:MM:SSZ`; `meta.source` berisi sumber asli dari pengguna.
- Audio hening ditolak sebagai galat (tidak ada nada untuk dianalisis).
- `librosa` hanya diimpor di `prepare.py`; `cli.py` memuat modul perintah secara malas agar edit/play tidak memuat librosa.
- Skrip event offline: urutan event dalam satu blok mengikuti urutan berkas; `t` di luar jangkauan wajar ditolak.

## Milestone 2 (M2)

- Voice "non-fading" untuk `max_voices`: `forced is None` dan `release_start is None`; voice yang sudah di-fade tidak dihitung, sehingga voice tertahan tidak melebihi `max_voices`.
- Sebelum voice baru, kelebihan voice non-fading di-fade paksa XFADE mulai umur sekarang; jumlah = `len(non-fading) - max_voices + 1`, sehingga setelah voice baru jumlahnya tepat `max_voices`.
- Fade paksa baru hanya menggantikan fade paksa lama bila waktu berakhirnya lebih awal; jika sama, yang lama dipertahankan.
- `fade_in(a) = min(1, a/FADE_IN)`; `fade_in_ms=0` berarti faktor 1. `TAIL_FADE_MS=0` berarti tanpa tail fade, voice berakhir di `eff_end`.
- "Envelope fade-out mencapai 0" diperiksa dari `min(release_env, tail_env, forced_env)`; sample dengan envelope 0 tidak dirender dan voice langsung `done`.
- Buffer keluaran Engine dialokasikan sekali di konstruktor dengan ukuran `blocksize`; `process(frames)` menerima `frames <= blocksize` dan mengembalikan view buffer yang sama.
- Engine menyimpan `last_started` (daftar `(vid, key)` yang mulai pada blok berjalan) dan `clip_count` untuk log debug; keduanya tidak mengubah perilaku audio.
- `process` menguras antrean di awal blok; semua command diterapkan berurutan pada umur voice saat itu (tanpa pemecahan blok).
- Resample memakai `scipy.signal.resample_poly` dengan rasio `dst/src` yang disederhanakan; offset slice dibulatkan ke sample terdekat dan `end` slice terakhir diset ke panjang audio hasil resample agar menutup seluruh audio (selisih maksimal 1 sample).
- Mode offline: event dipetakan ke blok `floor(t * sr / blocksize)`, diurutkan stabil `(t, urutan berkas)`, diterapkan di awal blok. Fase 1 semua blok sampai event terakhir; fase 2 tunggu voice selesai; fase 3 tambah `ceil(0.5*sr/blocksize)` blok hening.
- Command `quit` (tombol End) membuat event berikutnya diabaikan; voice yang sudah berbunyi tetap ditunggu selesai dan tail 0,5 s tetap ditambahkan.
- Render offline menulis WAV PCM16; `edit preview --render` menulis gabungan mentah `audio[start:eff_end]` per slice (tanpa fade tambahan) sebagai PCM16.
- `edit preview` tanpa `--render` memakai `sounddevice.play(..., blocking=True)`; `--render` tidak menyentuh sounddevice.

## Milestone 3 (M3)

- Device keyboard = device yang capabilities `EV_KEY`-nya memuat `KEY_A` (kode 30); filter `--device`/`--exclude` memakai substring peka huruf besar/kecil (persis "memuat SUBSTR").
- `--list-devices` membaca capabilities, mencetak `nama<TAB>path<TAB>phys`, lalu menutup device; tanpa device cocok/terbuka cetak pesan dan keluar kode 0. Mode live tanpa device bisa dibuka = galat kode 1 dengan saran grup `input` dan login ulang.
- `SYN_DROPPED` = status global: semua event dibuang sampai `SYN_REPORT` berikutnya, lalu `TriggerLogic.resync(union(active_keys))`; `SYN_REPORT` itu tidak diteruskan.
- Device yang gagal dibaca/dilepas dari selector tidak lagi ikut dalam union `active_keys`; pengguna dapat memakai `--exclude` untuk device virtual yang menggandakan event.
- Thread input memakai satu `selectors.DefaultSelector` dengan timeout 0,1 s agar bisa berhenti saat `quit_event` diset; event dibaca non-blocking lewat `device.read()`.
- Status line menampilkan pointer slice berikutnya (`i/N kind`), dan `N/N selesai` setelah pointer mencapai N; diperbarui sekitar tiap 100 ms dengan `\r`.
- Log `--debug` per trigger dicetak dari thread input (bukan callback audio): `t_event` (kernel), `t_recv` (`time.monotonic()`), dan semua command; latensi = `outputBufferDacTime` blok pertama voice - `t_recv` (perkiraan jam PortAudio, bukan pengganti loopback). Sample ter-clip dicetak saat keluar.
- Mapping `vid -> t_recv` diisi di thread input; `deque.append/popleft` menyerahkan latensi ke thread utama. Callback audio tidak mencetak, tanpa lock, tanpa I/O, tanpa alokasi besar.
- `quit` (tombol End), SIGINT, dan SIGTERM menyetel `threading.Event`; thread utama keluar, menghentikan stream, menunggu thread input, menutup semua device, lalu memulihkan signal handler.
- `yt-dlp`/`ffmpeg` dijalankan tanpa shell; path `yt-dlp` dicari di `PATH` atau folder yang sama dengan interpreter Python, dan folder `ffmpeg` ditambahkan ke `PATH` anak proses `yt-dlp`.
- `edit preview` memakai `sounddevice.play(..., blocking=True)` (resampling diurus PortAudio); mode `--render` tidak memuat sounddevice.

## Milestone 4 (M4)

- `edit` memakai `meta.params` dari `song.json` sebagai dasar dan **tidak** membaca `config.toml`; `--set` pada edit hanya menerima enam parameter slice.
- Perintah pengubah (`merge`, `split`, `nudge`, `threshold`) membangun keadaan baru via prosedur S; `song.json.bak` dibuat setelah keadaan valid, lalu `song.json` ditulis. Gagal = tidak ada berkas berubah.
- Untuk perintah baca-saja (`list`, `plot`, `preview`), `--set` hanya membentuk tampilan di memori dan tidak menulis/mencadangkan apa pun; untuk perintah pengubah, `--set` ikut disimpan ke `meta.params`.
- `split i T` membulatkan `T` ke sample terdekat; syarat jarak memakai `start + MIN_SLICE_MS <= t <= end - MIN_SLICE_MS` terhadap tepi penuh slice (`end` slice terakhir = panjang audio).
- Bila `split` menunjuk sample yang sudah punya kandidat (mis. nonaktif hasil merge), kandidat itu diaktifkan ulang dengan `strength=1.0`, `active=true`, `manual=true`; tidak ada kandidat ganda.
- `nudge i ±MS` menggeser kandidat `slices[i].start` `round(±MS * sr / 1000)` sample, jadi manual+aktif; harus dalam audio dan ≥ `MIN_SLICE_MS` dari semua kandidat aktif lain (boleh melintasi bila jarak akhir cukup). Kandidat nonaktif di posisi tujuan diserap agar `t` unik.
- `threshold X` menerima angka berhingga berapa pun; bila tidak ada kandidat aktif tersisa, prosedur S gagal dan tidak ada berkas yang ditulis. `threshold` tidak mengubah kandidat manual sama sekali.
- `.bak` selalu ditimpa oleh perintah pengubah berikutnya (satu tingkat undo); perintah baca-saja tidak menyentuhnya.
- `list`/`plot`/`preview` tanpa `--set` memakai `slices` tersimpan; dengan `--set` diturunkan ulang di memori dari `candidates` + `audio.wav`.

## Milestone 5 (M5)

- **Belum dijalankan.** Tiga rekaman nyata (lambat, cepat, berpedal) belum tersedia; loopback M-4 dan device 48000 Hz M-6 butuh perangkat keras.
- Tidak ada nilai default prepare/play yang diubah karena belum ada bukti dari rekaman nyata; seluruh default tetap sesuai bagian 12.
- `M-4` dan `M-6` berstatus belum diuji; hasil kalibrasi per rekaman belum ada.

## Milestone 6 (M6)

- README memuat instalasi, grup `input` + login ulang, penggunaan `prepare`/`edit`/`play`, mode offline, parameter, format `song.json`, pengujian, pemecahan masalah, batasan.
- Tes manual M-1 sampai M-6 tidak dapat dijalankan di lingkungan pengembangan (tanpa keyboard, keluaran audio, rekaman nyata); status dicatat apa adanya di README. M-1 butuh rekaman, M-2/M-3/M-5 keyboard, M-4 loopback, M-6 device 48000 Hz.
- M7 (GUI/editor visual) tidak dibuat karena opsional.

## Rilis

- Nama proyek diganti menjadi `nekono`/`Neko Piano`; perintah CLI menjadi `nekono`, paket Python `nekono`, dan kelas galat `NekonoError`.
- Lisensi memakai PolyForm Noncommercial 1.0.0: bebas dipakai, diubah, dan dibagikan untuk keperluan non-komersial; penggunaan komersial tidak diizinkan.
- Rilis GitHub memakai tag versi 0.3.0 dengan lampiran paket wheel dan arsip sumber.
