# falak-ephemeris-mcp

Server MCP (`stdio`) lokal berbasis Python dan Skyfield untuk perhitungan falak deterministik menggunakan kernel efemeris JPL `de421.bsp`.

## Lingkungan yang Diuji

- Python: `3.12.6` (Windows)
- `skyfield`: `1.55`
- `mcp`: `2.4.0`
- `pytest`: `9.2.0`
- `tzdata`: `2026.6`
- Kernel efemeris: `de421.bsp` (`JD 2414864.50`–`JD 2471184.50`, `1899-07-28` s.d. `2053-10-08`). Batas aman kode memakai margin 1 hari dari tepi kernel (sekitar `1899-07-29` s.d. `2053-10-07` pada skala `TT/TDB`).

`FalakEngine` memakai `loader.timescale(builtin=True)` dan membaca kernel dari `data/de421.bsp` sehingga tidak melakukan permintaan jaringan saat runtime.

## Instalasi Lokal

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -c "from skyfield.api import Loader; print(Loader('data')('de421.bsp'))"
```

File `data/*.bsp` dan `.venv/` diabaikan oleh `.gitignore`.

## Daftar Tools

1. `cari_ijtima(tahun, bulan, zona_waktu="Asia/Makassar")`  
   Mencari momen konjungsi astronomis geosentris (selisih bujur ekliptika *of date* = `0°`) dalam satu bulan Masehi lokal.
2. `hitung_posisi_hilal(tanggal_lokal, lat, lon, elevasi_m=0.0, zona_waktu="Asia/Makassar", suhu_c=None, tekanan_mbar=None)`  
   Menghitung waktu *ghurub* lokal, waktu Bulan terbenam terdekat dalam jendela `±6` jam, umur bulan sejak *ijtima'* terakhir, *lag time*, tinggi hilal, total koreksi ufuk *ghurub* (`total_koreksi_ufuk_ghurub_deg`), elongasi geosentris dan toposentris, azimut, serta semidiameter.
3. `evaluasi_kriteria_mabims(tanggal_lokal, lat, lon, elevasi_m=0.0, zona_waktu="Asia/Makassar", suhu_c=None, tekanan_mbar=None, mode_tinggi="hakiki", mode_elongasi="geosentris")`  
   Mengevaluasi syarat geometris Neo-MABIMS (tinggi `>= 3.0°` dan elongasi `>= 6.4°`) untuk **satu koordinat pengamat**. Nilai `mode_tinggi="mari"` mewajibkan `suhu_c` dan `tekanan_mbar` diisi keduanya.
4. `hitung_arah_kiblat(lat, lon)`  
   Menghitung azimut *great-circle* dari utara sejati searah jarum jam dan jarak bola Bumi menuju Ka'bah.

Setiap respons `cari_ijtima` dan `hitung_posisi_hilal` menyertakan metadata `ephemeris`, `rentang_aman_kernel`, `model_version`, dan `sitasi_model` (untuk `hitung_arah_kiblat`, `sitasi_model` hanya merujuk model bola Bumi non-WGS84 tanpa kernel efemeris). Error validasi input (`ValueError`) diteruskan sebagai `ToolError` sehingga klien menerima pesan penyebab aslinya (`is_error=True` melalui `stdio`).

## Asumsi dan Persamaan Fisis

- **Kerendahan ufuk semu standar (*apparent dip*):** $\text{dip} = (1.76 / 60)\sqrt{h}$ derajat ($h \ge 0$ meter). Rumus ini sudah memuat pendekatan refraksi terestrial rata-rata; berbeda dari *dip* geometris murni ($\approx 1.93'\sqrt{h}$ untuk radius Bumi `6371.0088 km`).
- **Semidiameter piringan:** $\text{sd} = \arcsin(R / d)$, dengan $R_\odot = 695700.0$ km dan $R_\text{Bulan} = 1737.4$ km.
- **Kriteria terbenam (*ghurub* dan *moonset*):** tepi atas piringan melintasi ufuk saat $\text{alt} + 34'/60 + \text{sd} + \text{dip} = 0$, dicari dengan *bisection* 32 iterasi pada *grid* bracketing minimal 15 menit. Nilai presisi penuh koreksi ufuk *ghurub* dilaporkan di `geometri_deg.total_koreksi_ufuk_ghurub_deg`.
- **Refraksi hilal:** tidak aktif secara *default*. `suhu_c` dan `tekanan_mbar` wajib diisi keduanya atau dikosongkan keduanya; bila kosong, `tinggi_hilal_refraksi_tanpa_dip` dan `tinggi_hilal_mari` bernilai `null`. Waktu *ghurub* dan *moonset* tetap memakai refraksi ufuk standar `34'` (konstan); input `suhu_c` dan `tekanan_mbar` hanya memengaruhi `tinggi_hilal_refraksi_tanpa_dip` dan `tinggi_hilal_mari`.
- **Arah kiblat:** model bola Bumi (*great-circle*, $R = 6371.0088$ km) ke koordinat Ka'bah `(21.422487°, 39.826206°)`.

## Hasil Uji Terverifikasi

Jalankan seluruh suite pengujian (fisika inti, validasi eksternal JPL Horizons offline, wrapper tool, dan integrasi `stdio` subproses) dengan:

```powershell
.venv\Scripts\python.exe -m pytest -v
```

Status `v0.1.0`: **`28 passed`** (`4.85s`).

### Validasi Eksternal: `falak_core` (`DE421`) vs NASA JPL Horizons (`DE441`)

Fixture respons mentah diambil melalui `scripts/fetch_horizons_refs.py` (`APPARENT='AIRLESS'`, `DEG`, `CSV`) dan disimpan di `tests/fixtures/horizons_2026-03-19.json` agar pengujian tetap 100% *offline* dan dapat diaudit. Stempel waktu evaluasi `ghurub_utc` berasal dari `falak_core.py`, sedangkan seluruh sudut pembanding berasal murni dari server JPL Horizons.

Residual (`falak_core DE421 − Horizons DE441`) pada `2026-03-19` (`elevasi_m=0.0`):

| Kota | `sun_az` (° / ″) | `sun_el` (° / ″) | `moon_az` (° / ″) | `moon_el` (° / ″) | `elong_topo` (° / ″) | `elong_geo` (° / ″) |
| --- | --- | --- | --- | --- | --- | --- |
| Jakarta (WIB) | `+0.000002` (`+0.007″`) | `+0.000025` (`+0.090″`) | `0.000000` (`0.000″`) | `+0.000025` (`+0.090″`) | `+0.000026` (`+0.094″`) | `-0.000044` (`-0.158″`) |
| Banjarmasin (WITA) | `+0.000002` (`+0.007″`) | `+0.000026` (`+0.094″`) | `-0.000001` (`-0.004″`) | `+0.000025` (`+0.090″`) | `+0.000008` (`+0.029″`) | `-0.000050` (`-0.180″`) |
| Jayapura (WIT) | `+0.000001` (`+0.004″`) | `+0.000027` (`+0.097″`) | `-0.000001` (`-0.004″`) | `+0.000026` (`+0.094″`) | `-0.000048` (`-0.173″`) | `+0.000042` (`+0.151″`) |

Toleransi tes ditetapkan `1e-4°` (`0.36″`): selisih `az` aktual `≤ 0.007″`, `el` aktual `≤ 0.097″`, dan elongasi (`S-O-T`) berada di dalam batas kuantisasi pembulatan 4 desimal Horizons (`±0.00005°` / `±0.180″`).

### Contoh Keluaran Lokal (`2026-03-19`, Banjarmasin, `elevasi_m=0.0`, tanpa atmosfer)

- *Ijtima'* (dari `cari_ijtima`): `2026-03-19T01:23:28.730722+00:00` (`09:23:28.730722+08:00`)
- *Ghurub* lokal: `2026-03-19T18:32:49.452887+08:00`
- Umur bulan: `9.16` jam | *Lag time*: `10.18` menit
- Tinggi hilal hakiki: `1.6244°` | Elongasi geosentris: `5.4367°` | Elongasi toposentris: `4.8769°`
- Status Neo-MABIMS (`hakiki`, `geosentris`): `false` (margin tinggi `-1.3756°`, margin elongasi `-0.9633°`)
- Arah kiblat: `292.8665°` dari utara sejati, jarak `8574.31` km

## Batasan dan Hal yang Tidak Dicakup

- Bukan penetapan resmi awal bulan Hijriah; di Indonesia penetapan mengikuti keputusan otoritas terkait.
- Evaluasi Neo-MABIMS berlaku untuk **satu koordinat** dan tidak boleh dipakai untuk menyimpulkan penggenapan bulan 30 hari (*istikmal*) secara nasional, karena dalam skema *wilayatul hukmi* wilayah paling barat memiliki umur Bulan lebih tua saat *ghurub* lokal.
- Lolos ambang geometris MABIMS bukan jaminan hilal pasti teramati secara optis. Awan, polusi cahaya, kontras senja, dan refraksi lokal tidak dimodelkan.
- Model kiblat memakai bola Bumi (bukan ellipsoid WGS84) dan belum dikoreksi deklinasi magnetik kompas.
- Tanggal tanpa peristiwa *ghurub* (misalnya wilayah kutub pada solstis) mengembalikan error.
- `instructions` dan `meta.sitasi_model` disediakan oleh server untuk mendorong transparansi sitasi, namun pencantuman akhir di jawaban bahasa alami tetap bergantung pada kepatuhan klien LLM.
