[English](README.md) | [Bahasa Indonesia](README.id.md)

# BeatCut (Auto Beat-Sync & Velocity Cutter)

BeatCut adalah AI Agent Skill sekaligus toolkit CLI untuk menyinkronkan potongan video dengan ketukan musik. Tool ini mendeteksi beat dan onset langsung dari sinyal audio memakai `librosa`, mengunci tiap potongan ke frame constant-frame-rate (CFR) yang presisi, merender video hard-cut atau velocity speed-ramp lewat FFmpeg, serta mengekspor timeline yang siap diedit untuk Remotion (TSX + JSON) dan Adobe After Effects (ES3 JSX).

Untuk panduan pemakaian oleh coding agent dan detail perintah modular, lihat [SKILL.md](./SKILL.md).

## Fitur Utama

- **Deteksi beat dan onset akustik asli**: Memakai `librosa.beat.beat_track` dengan pemisahan perkusi HPSS dan peak snapping sub-hop (`beats`, `onsets`, dan `hybrid`), bukan potong pakai interval detik tetap.
- **Bebas A/V drift**: Setiap timestamp beat langsung dibulatkan ke nomor frame integer (`round(t * fps)`) dan jumlah frame per segmen dikunci di FFmpeg (`-fps_mode cfr`), jadi durasi audio dan video tetap klop sampai akhir.
- **Hard cut dan velocity speed-ramp**: Mendukung rotasi banyak klip (`round_robin`, `shuffle`, `energy_sorted`), lompat adegan untuk satu klip panjang, mode velocity kontinu pada satu shot (`--continuous`), kilatan beat opsional (`--beat-flash`), dan interpolasi optical-flow opsional (`--optical-flow`).
- **Ekspor ke Remotion dan After Effects**: Menghasilkan komponen Remotion siap pakai (`BeatSyncComposition.tsx` + `beatTimeline.json`) serta ExtendScript After Effects berbasis ES3 (`.jsx`) lengkap dengan marker beat dan kurva Time Remap `KeyframeEase`.
- **Verifikasi sinkronisasi otomatis**: Mengecek hasil `.mp4` memakai `ffprobe`, mencocokkan frame pergantian gambar dengan timestamp beat, dan mengukur rasio kecepatan gerak velocity antara momen hentakan beat dan bagian slow-mo.

## Prasyarat

- Python 3.10+
- `ffmpeg` dan `ffprobe` sudah terpasang di `PATH`

Pasang dependensi Python:

```bash
pip install -r requirements.txt
```

## Mulai Cepat

### 1. Montase Hard-Cut Mengikuti Beat (MP4)

```bash
python scripts/beat_sync.py \
  --audio tests/fixtures/beat_120bpm.wav \
  --clips tests/fixtures/clip_a.mp4 tests/fixtures/clip_b.mp4 tests/fixtures/clip_c.mp4 \
  --mode hard_cut \
  --fps 30 \
  --out output/hard_cut.mp4 \
  --verify
```

### 2. Render Velocity Speed-Ramp + Ekspor Remotion & After Effects

```bash
python scripts/beat_sync.py \
  --audio tests/fixtures/beat_120bpm.wav \
  --clips tests/fixtures/clip_a.mp4 tests/fixtures/clip_b.mp4 tests/fixtures/clip_c.mp4 \
  --mode velocity \
  --velocity-preset dramatic \
  --fps 30 \
  --beat-flash \
  --out output/velocity.mp4 \
  --remotion-dir output/remotion \
  --ae-jsx output/beat_sync.jsx \
  --verify
```

### 3. Ekspor Skrip Timeline Saja (Tanpa Render FFmpeg)

```bash
python scripts/beat_sync.py \
  --audio tests/fixtures/beat_120bpm.wav \
  --clips tests/fixtures/clip_a.mp4 tests/fixtures/clip_b.mp4 \
  --mode velocity \
  --fps 30 \
  --skip-render \
  --remotion-dir output/remotion \
  --ae-jsx output/beat_sync.jsx
```

## Preset Velocity

Setiap segmen velocity memakai kurva kecepatan raised-cosine kontinu (`g(x) = x - (A / 2*pi) * sin(2*pi*x)`): melaju cepat tepat saat beat masuk, melambat di tengah ketukan, lalu naik lagi menjelang beat berikutnya:

| Preset | Kedalaman Kurva (`A`) | Kecepatan Rata-rata | Kecepatan Puncak (Beat Hit) | Kecepatan Slow-Mo (Tengah Beat) |
| :--- | :---: | :---: | :---: | :---: |
| `smooth` | `0.50` | `1.00x` | `2.00x` | `0.67x` |
| `punchy` (default) | `0.68` | `1.00x` | `3.13x` | `0.60x` |
| `dramatic` | `0.78` | `0.90x` | `4.09x` | `0.51x` |
| `flash` | `0.82` | `1.10x` | `6.11x` | `0.60x` |

Nilai preset bisa ditimpa manual lewat `--velocity-depth` (`0.0` sampai `0.88`) dan `--avg-speed`.

## Menjalankan Skrip Secara Terpisah

Jalankan tiap tahap sendiri kalau mau mengecek atau mengubah file JSON di tengah proses:

```bash
# 1. Deteksi beat -> beats.json
python scripts/beat_detect.py --audio song.mp3 --out work/beats.json --mode beats --every-n-beats 1

# 2. Susun rencana timeline presisi frame -> timeline.json
python scripts/timeline_planner.py --beats work/beats.json --clips clip1.mp4 clip2.mp4 --out work/timeline.json --mode velocity --fps 30

# 3. Render MP4 lewat FFmpeg
python scripts/ffmpeg_render.py --timeline work/timeline.json --out output/edit.mp4 --crf 18 --preset medium

# 4. Ekspor komposisi Remotion
python scripts/export_remotion.py --timeline work/timeline.json --out-dir output/remotion

# 5. Ekspor ExtendScript After Effects (.jsx)
python scripts/export_ae.py --timeline work/timeline.json --out output/beat_sync.jsx

# 6. Verifikasi sinkronisasi A/V, frame cut visual, dan rasio gerak velocity
python scripts/verify_sync.py --video output/edit.mp4 --timeline work/timeline.json --check-velocity
```

## Struktur Proyek

```text
BeatCut/
├── SKILL.md                  # Panduan skill untuk coding agent (bahasa Inggris)
├── README.md                 # Dokumentasi bahasa Inggris
├── README.id.md              # Dokumentasi bahasa Indonesia
├── requirements.txt          # Dependensi Python
├── scripts/
│   ├── beat_detect.py        # Detektor beat/onset librosa (HPSS + peak snapping)
│   ├── timeline_planner.py   # Penyusun timeline presisi frame dan kurva velocity
│   ├── ffmpeg_render.py      # Renderer FFmpeg CFR dengan filter script dan chunking batch
│   ├── export_remotion.py    # Eksporter Remotion TSX + JSON
│   ├── export_ae.py          # Eksporter Adobe After Effects ES3 JSX
│   ├── verify_sync.py        # Verifikator ffprobe + cut frame visual dan kurva velocity
│   └── beat_sync.py          # CLI terpadu end-to-end
├── examples/
│   ├── run_examples.ps1      # Contoh perintah PowerShell
│   ├── remotion_sample/      # Contoh hasil ekspor Remotion TSX + JSON
│   └── ae_sample/            # Contoh hasil ekspor After Effects JSX
└── tests/
    ├── generate_fixtures.py  # Generator audio sintetis 120 BPM + klip bernomor frame
    ├── test_e2e.py           # Suite pengujian end-to-end (unittest)
    └── fixtures/             # Audio dan klip video uji hasil generator
```

## Memasang sebagai AI Agent Skill

Salin folder repositori ini ke direktori skill agen:

- Cakupan proyek: `.agents/skills/auto-beat-sync/`
- Cakupan global: `~/.gemini/config/skills/auto-beat-sync/`

Coding agent akan membaca [SKILL.md](./SKILL.md) secara otomatis saat diminta membuat edit video beat-sync, velocity speed-ramp, atau ekspor timeline Remotion dan After Effects.

## Pengujian End-to-End

Buat ulang fixture sintetis 120 BPM lalu jalankan seluruh pengujian:

```bash
python tests/generate_fixtures.py
python -m unittest tests/test_e2e.py -v
```

Hal yang diverifikasi oleh test suite:
- Detektor beat mengunci tempo audio sintetis 120 BPM dengan toleransi `+/- 2.5 BPM` dan selisih tiap beat interior `<= 25 ms`.
- Hasil render MP4 mode hard-cut maupun velocity punya jumlah frame CFR yang pas dengan selisih durasi audio-video `<= 0.06s`.
- Pergantian visual di video MP4 cocok 100% dengan frame beat interior dalam toleransi `+/- 1` frame.
- Render velocity benar-benar bergerak lebih cepat di momen hentakan beat dibanding bagian slow-mo (`rasio >= 1.25x`).
- Total frame sub-fase di `beatTimeline.json` Remotion sama persis dengan `durationInFrames`, dan file `.jsx` After Effects lolos parsing sebagai ES3 JavaScript.
