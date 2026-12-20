"""Mesin perhitungan falak murni berbasis Skyfield (tanpa dependensi MCP)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import math
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
from skyfield import almanac
from skyfield.api import Loader, wgs84

MODEL_VERSION = "0.1.0"
KERNEL_NAME = "de421.bsp"
DEFAULT_KERNEL_PATH = Path(__file__).resolve().parent / "data" / KERNEL_NAME

# Rentang aktual de421.bsp dari output loader di mesin lokal (skala TT/TDB).
KERNEL_MIN_JD = 2414864.50  # 1899-07-28
KERNEL_MAX_JD = 2471184.50  # 2053-10-08
# Margin 1 hari dari tepi kernel.
KERNEL_SAFE_RANGE_LABEL = "sekitar 1899-07-29 s.d. 2053-10-07 (TT/TDB)"

KABAH_LAT_DEG = 21.422487
KABAH_LON_DEG = 39.826206
MEAN_EARTH_RADIUS_KM = 6371.0088

SOLAR_RADIUS_KM = 695700.0
MOON_RADIUS_KM = 1737.4
# Refraksi atmosfer standar di ufuk (34 menit busur) untuk penentuan terbit/terbenam.
STANDARD_HORIZON_REFRACTION_DEG = 34.0 / 60.0

MABIMS_MIN_ALT_DEG = 3.0
MABIMS_MIN_ELONG_DEG = 6.4


def _to_float(value: Any, name: str) -> float:
    """Konversi nilai numerik/NumPy ke float native Python dan pastikan finite."""
    if isinstance(value, bool):
        raise ValueError(f"Parameter '{name}' tidak boleh bertipe bool.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"Nilai '{name}' tidak finite: {value!r}")
    return result


def _validate_timezone(zona_waktu: str) -> ZoneInfo:
    if not isinstance(zona_waktu, str) or not zona_waktu.strip():
        raise ValueError("zona_waktu harus berupa string IANA non-kosong, mis. 'Asia/Makassar'.")
    try:
        return ZoneInfo(zona_waktu)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"zona_waktu tidak dikenali: {zona_waktu!r}. "
            "Gunakan nama IANA seperti 'Asia/Jakarta', 'Asia/Makassar', atau 'Asia/Jayapura'."
        ) from exc


def _validate_coords(lat: float, lon: float, elevasi_m: float = 0.0) -> tuple[float, float, float]:
    lat_f = _to_float(lat, "lat")
    lon_f = _to_float(lon, "lon")
    elev_f = _to_float(elevasi_m, "elevasi_m")
    if not (-90.0 <= lat_f <= 90.0):
        raise ValueError(f"lat harus di antara -90 dan 90 derajat, diterima: {lat_f}")
    if not (-180.0 <= lon_f <= 180.0):
        raise ValueError(f"lon harus di antara -180 dan 180 derajat, diterima: {lon_f}")
    if elev_f < 0.0:
        raise ValueError(f"elevasi_m tidak boleh negatif, diterima: {elev_f}")
    return lat_f, lon_f, elev_f


def _validate_atmosphere(
    suhu_c: float | None,
    tekanan_mbar: float | None,
) -> tuple[float | None, float | None]:
    # Jangan menebak kondisi atmosfer diam-diam: kedua parameter harus diisi atau kosong bersama.
    if (suhu_c is None) != (tekanan_mbar is None):
        raise ValueError("suhu_c dan tekanan_mbar harus diisi keduanya atau dikosongkan keduanya.")
    if suhu_c is None or tekanan_mbar is None:
        return None, None
    suhu_f = _to_float(suhu_c, "suhu_c")
    tek_f = _to_float(tekanan_mbar, "tekanan_mbar")
    if not (-100.0 <= suhu_f <= 80.0):
        raise ValueError(f"suhu_c di luar rentang wajar (-100 s.d. 80 C): {suhu_f}")
    if not (100.0 <= tek_f <= 1200.0):
        raise ValueError(f"tekanan_mbar di luar rentang wajar (100 s.d. 1200 mbar): {tek_f}")
    return suhu_f, tek_f


def _parse_local_date(tanggal_lokal: str) -> date:
    if not isinstance(tanggal_lokal, str):
        raise ValueError("tanggal_lokal harus berupa string ISO 'YYYY-MM-DD'.")
    try:
        return date.fromisoformat(tanggal_lokal)
    except ValueError as exc:
        raise ValueError(
            f"Format tanggal_lokal tidak valid: {tanggal_lokal!r}. Gunakan 'YYYY-MM-DD'."
        ) from exc


def _validate_jd_range(jd_tt: float, label: str) -> None:
    margin = 1.0  # Jaga jarak 1 hari dari tepi kernel agar pencarian jendela tidak melewati batas.
    if not (KERNEL_MIN_JD + margin <= jd_tt <= KERNEL_MAX_JD - margin):
        raise ValueError(
            f"Waktu '{label}' (JD TT {jd_tt:.2f}) berada di luar rentang aman "
            f"{KERNEL_NAME} ({KERNEL_MIN_JD + margin:.2f} s.d. {KERNEL_MAX_JD - margin:.2f}, "
            f"{KERNEL_SAFE_RANGE_LABEL})."
        )


def _dip_deg(elevasi_m: float) -> float:
    """Kerendahan ufuk semu standar (apparent dip): 1.76' * sqrt(elevasi_m).

    Sudah memuat pendekatan refraksi terestrial rata-rata; berbeda dari dip
    geometris murni (~1.93' * sqrt(elevasi_m) untuk jari-jari Bumi 6371.0088 km).
    """
    return (1.76 / 60.0) * math.sqrt(elevasi_m)


def _to_iso_pair(t: Any, tz: ZoneInfo) -> tuple[str, str]:
    dt_utc = t.utc_datetime()
    dt_local = dt_utc.astimezone(tz)
    return dt_utc.isoformat(), dt_local.isoformat()


class FalakEngine:
    """Pembungkus komputasi efemeris lokal; kernel dimuat sekali saat inisialisasi."""

    def __init__(self, kernel_path: Path | str = DEFAULT_KERNEL_PATH) -> None:
        path = Path(kernel_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(
                f"Kernel efemeris tidak ditemukan: {path}. "
                "Unduh de421.bsp ke folder data/ terlebih dahulu (tidak diunduh otomatis)."
            )
        # builtin=True menjaga agar timescales tidak melakukan permintaan jaringan saat runtime.
        loader = Loader(str(path.parent), verbose=False)
        self.ts = loader.timescale(builtin=True)
        self.eph = loader(path.name)
        self.earth = self.eph["earth"]
        self.sun = self.eph["sun"]
        self.moon = self.eph["moon"]
        self.kernel_name = path.name

    def _find_setting_times(
        self,
        observer: Any,
        target: Any,
        radius_km: float,
        start_tt: float,
        end_tt: float,
        dip_deg: float,
    ) -> list[Any]:
        """Cari waktu terbenam saat tepi atas piringan melintasi ufuk terkoreksi refraksi dan dip semu."""
        span_days = end_tt - start_tt
        if span_days <= 0.0:
            raise ValueError("Rentang waktu pencarian terbenam harus positif.")
        steps = max(17, int(span_days * 96) + 1)  # Minimal resolusi 15 menit untuk bracketing.
        grid_tt = np.linspace(start_tt, end_tt, steps)
        t_grid = self.ts.tt_jd(grid_tt)

        obs_grid = observer.at(t_grid).observe(target).apparent()
        alt_arr = obs_grid.altaz()[0].degrees
        dist_km = obs_grid.distance().km
        sd_arr = np.degrees(np.arcsin(np.clip(radius_km / dist_km, 0.0, 1.0)))
        diff = alt_arr + STANDARD_HORIZON_REFRACTION_DEG + sd_arr + dip_deg

        def alt_diff(jd_tt: float) -> float:
            t_single = self.ts.tt_jd(jd_tt)
            obs_s = observer.at(t_single).observe(target).apparent()
            alt_s = float(obs_s.altaz()[0].degrees)
            dist_s = float(obs_s.distance().km)
            sd_s = math.degrees(math.asin(min(1.0, max(0.0, radius_km / dist_s))))
            return alt_s + STANDARD_HORIZON_REFRACTION_DEG + sd_s + dip_deg

        results: list[Any] = []
        for idx in range(len(diff) - 1):
            if diff[idx] >= 0.0 and diff[idx + 1] < 0.0:
                lo = float(grid_tt[idx])
                hi = float(grid_tt[idx + 1])
                for _ in range(32):  # Lebar akhir < 0.001 detik.
                    mid = 0.5 * (lo + hi)
                    if alt_diff(mid) >= 0.0:
                        lo = mid
                    else:
                        hi = mid
                results.append(self.ts.tt_jd(0.5 * (lo + hi)))
        return results

    def cari_ijtima(
        self,
        tahun: int,
        bulan: int,
        zona_waktu: str = "Asia/Makassar",
    ) -> dict[str, Any]:
        """Cari momen konjungsi astronomis (ijtima') dalam satu bulan Masehi lokal."""
        if isinstance(tahun, bool) or not isinstance(tahun, int):
            raise ValueError("tahun harus berupa integer.")
        if isinstance(bulan, bool) or not isinstance(bulan, int) or not (1 <= bulan <= 12):
            raise ValueError(f"bulan harus integer 1 s.d. 12, diterima: {bulan!r}")

        tz = _validate_timezone(zona_waktu)
        dt_start_local = datetime(tahun, bulan, 1, 0, 0, tzinfo=tz)
        if bulan == 12:
            dt_end_local = datetime(tahun + 1, 1, 1, 0, 0, tzinfo=tz)
        else:
            dt_end_local = datetime(tahun, bulan + 1, 1, 0, 0, tzinfo=tz)

        t0 = self.ts.from_datetime(dt_start_local.astimezone(timezone.utc))
        t1 = self.ts.from_datetime(dt_end_local.astimezone(timezone.utc))
        _validate_jd_range(float(t0.tt), "awal_bulan")
        _validate_jd_range(float(t1.tt), "akhir_bulan")

        times, events = almanac.find_discrete(t0, t1, almanac.moon_phases(self.eph))
        daftar_ijtima: list[dict[str, Any]] = []
        for t_ev, ev_code in zip(times, events):
            if int(ev_code) != 0:  # 0 = New Moon (konjungsi bujur ekliptika geosentris).
                continue
            _, sun_lon, _ = (
                self.earth.at(t_ev).observe(self.sun).apparent().ecliptic_latlon(epoch="date")
            )
            _, moon_lon, _ = (
                self.earth.at(t_ev).observe(self.moon).apparent().ecliptic_latlon(epoch="date")
            )
            utc_iso, lokal_iso = _to_iso_pair(t_ev, tz)
            daftar_ijtima.append(
                {
                    "ijtima_utc": utc_iso,
                    "ijtima_lokal": lokal_iso,
                    "jd_tt": _to_float(t_ev.tt, "jd_tt"),
                    "jd_ut1_utc_approx": _to_float(t_ev.ut1, "jd_ut1"),
                    "bujur_ekliptika_matahari_deg": _to_float(sun_lon.degrees % 360.0, "sun_lon"),
                    "bujur_ekliptika_bulan_deg": _to_float(moon_lon.degrees % 360.0, "moon_lon"),
                }
            )

        sitasi_model = (
            f"falak-ephemeris-mcp v{MODEL_VERSION} | kernel {self.kernel_name} "
            f"({KERNEL_SAFE_RANGE_LABEL})"
        )

        return {
            "status": "ok",
            "meta": {
                "ephemeris": self.kernel_name,
                "rentang_aman_kernel": KERNEL_SAFE_RANGE_LABEL,
                "model_version": MODEL_VERSION,
                "sitasi_model": sitasi_model,
                "tahun": tahun,
                "bulan": bulan,
                "zona_waktu": zona_waktu,
                "definisi": "Konjungsi astronomis geosentris (selisih bujur ekliptika of date = 0 deg).",
            },
            "jumlah_ijtima": len(daftar_ijtima),
            "daftar_ijtima": daftar_ijtima,
            "catatan": (
                "Hanya mencari waktu konjungsi astronomis; bukan penetapan awal bulan Hijriah. "
                f"Sumber: {sitasi_model}."
            ),
        }

    def hitung_posisi_hilal(
        self,
        tanggal_lokal: str,
        lat: float,
        lon: float,
        elevasi_m: float = 0.0,
        zona_waktu: str = "Asia/Makassar",
        suhu_c: float | None = None,
        tekanan_mbar: float | None = None,
    ) -> dict[str, Any]:
        """Hitung posisi Matahari dan Bulan saat ghurub lokal beserta metadata fisisnya."""
        tgl = _parse_local_date(tanggal_lokal)
        lat_f, lon_f, elev_f = _validate_coords(lat, lon, elevasi_m)
        tz = _validate_timezone(zona_waktu)
        suhu_f, tek_f = _validate_atmosphere(suhu_c, tekanan_mbar)

        dt_start_local = datetime.combine(tgl, time(0, 0), tzinfo=tz)
        dt_end_local = datetime.combine(tgl + timedelta(days=1), time(0, 0), tzinfo=tz)
        t_start = self.ts.from_datetime(dt_start_local.astimezone(timezone.utc))
        t_end = self.ts.from_datetime(dt_end_local.astimezone(timezone.utc))
        _validate_jd_range(float(t_start.tt), "awal_hari")
        _validate_jd_range(float(t_end.tt), "akhir_hari")

        topos = wgs84.latlon(lat_f, lon_f, elevation_m=elev_f)
        observer = self.earth + topos
        dip = _dip_deg(elev_f)

        sunsets = self._find_setting_times(
            observer, self.sun, SOLAR_RADIUS_KM, float(t_start.tt), float(t_end.tt), dip
        )
        if not sunsets:
            raise ValueError(
                f"Tidak ditemukan waktu Matahari terbenam (ghurub) pada {tanggal_lokal} "
                f"di ({lat_f}, {lon_f})."
            )
        t_ghurub = sunsets[0]
        ghurub_utc, ghurub_lokal = _to_iso_pair(t_ghurub, tz)

        # Posisi geosentris (pusat Bumi) dan toposentris (pengamat di permukaan Bumi).
        g_sun = self.earth.at(t_ghurub).observe(self.sun).apparent()
        g_moon = self.earth.at(t_ghurub).observe(self.moon).apparent()
        o_sun = observer.at(t_ghurub).observe(self.sun).apparent()
        o_moon = observer.at(t_ghurub).observe(self.moon).apparent()

        alt_s, az_s, dist_s = o_sun.altaz()
        alt_m, az_m, dist_m = o_moon.altaz()

        sd_sun_deg = math.degrees(math.asin(SOLAR_RADIUS_KM / float(dist_s.km)))
        sd_moon_deg = math.degrees(math.asin(MOON_RADIUS_KM / float(dist_m.km)))
        total_koreksi_ufuk_ghurub_deg = _to_float(
            STANDARD_HORIZON_REFRACTION_DEG + sd_sun_deg + dip,
            "total_koreksi_ufuk_ghurub_deg",
        )

        tinggi_hakiki = _to_float(alt_m.degrees, "tinggi_hakiki")
        tinggi_hakiki_dip = _to_float(tinggi_hakiki + dip, "tinggi_hakiki_dip")

        refraksi_aktif = suhu_f is not None and tek_f is not None
        if refraksi_aktif:
            alt_m_ref, _, _ = o_moon.altaz(temperature_C=suhu_f, pressure_mbar=tek_f)
            tinggi_refraksi: float | None = _to_float(alt_m_ref.degrees, "tinggi_refraksi")
            tinggi_mari: float | None = _to_float(tinggi_refraksi + dip, "tinggi_mari")
        else:
            tinggi_refraksi = None
            tinggi_mari = None

        elong_geo = _to_float(g_sun.separation_from(g_moon).degrees, "elongasi_geosentris")
        elong_topo = _to_float(o_sun.separation_from(o_moon).degrees, "elongasi_toposentris")

        # Jendela +/- 6 jam sekitar ghurub mencakup kasus hilal muda (terbenam sebelum atau sesudah Matahari).
        moonsets = self._find_setting_times(
            observer,
            self.moon,
            MOON_RADIUS_KM,
            float(t_ghurub.tt) - 0.25,
            float(t_ghurub.tt) + 0.25,
            dip,
        )
        if moonsets:
            t_moonset = min(moonsets, key=lambda t_ms: abs(float(t_ms.tt) - float(t_ghurub.tt)))
            lag_time_menit: float | None = _to_float(
                (float(t_moonset.tt) - float(t_ghurub.tt)) * 1440.0,
                "lag_time_menit",
            )
            moonset_utc, moonset_lokal = _to_iso_pair(t_moonset, tz)
        else:
            lag_time_menit = None
            moonset_utc = None
            moonset_lokal = None

        lookback_start_tt = max(float(t_ghurub.tt) - 35.0, KERNEL_MIN_JD + 0.1)
        t_lb_start = self.ts.tt_jd(lookback_start_tt)
        t_lb_end = self.ts.tt_jd(float(t_ghurub.tt))
        ph_times, ph_events = almanac.find_discrete(
            t_lb_start, t_lb_end, almanac.moon_phases(self.eph)
        )
        new_moons = [t_ev for t_ev, code in zip(ph_times, ph_events) if int(code) == 0]
        if new_moons:
            t_ijtima = new_moons[-1]
            ijtima_utc, ijtima_lokal = _to_iso_pair(t_ijtima, tz)
            umur_bulan_jam: float | None = _to_float(
                (float(t_ghurub.tt) - float(t_ijtima.tt)) * 24.0,
                "umur_bulan_jam",
            )
        else:
            ijtima_utc = None
            ijtima_lokal = None
            umur_bulan_jam = None

        sitasi_model = (
            f"falak-ephemeris-mcp v{MODEL_VERSION} | kernel {self.kernel_name} "
            f"({KERNEL_SAFE_RANGE_LABEL})"
        )
        status_refraksi = (
            f"aktif (suhu_c={suhu_f}, tekanan_mbar={tek_f})"
            if refraksi_aktif
            else "nonaktif (suhu_c dan tekanan_mbar kosong; tinggi_hilal_mari=null)"
        )

        return {
            "status": "ok",
            "meta": {
                "ephemeris": self.kernel_name,
                "rentang_aman_kernel": KERNEL_SAFE_RANGE_LABEL,
                "model_version": MODEL_VERSION,
                "sitasi_model": sitasi_model,
                "tanggal_lokal": tanggal_lokal,
                "lokasi": {
                    "lat_deg": lat_f,
                    "lon_deg": lon_f,
                    "elevasi_m": elev_f,
                    "zona_waktu": zona_waktu,
                },
                "asumsi_fisis": {
                    "refraksi_ghurub_standar_deg": _to_float(
                        STANDARD_HORIZON_REFRACTION_DEG, "refraksi_ghurub_standar_deg"
                    ),
                    "kerendahan_ufuk_dip_deg": _to_float(dip, "dip_deg"),
                    "definisi_dip": (
                        "Dip semu standar 1.76' * sqrt(elevasi_m), sudah memuat pendekatan "
                        "refraksi terestrial rata-rata (bukan dip geometris murni ~1.93' * sqrt(elevasi_m))."
                    ),
                    "refraksi_hilal_aktif": refraksi_aktif,
                    "status_refraksi_hilal": status_refraksi,
                    "suhu_c": suhu_f,
                    "tekanan_mbar": tek_f,
                    "catatan_refraksi_waktu_terbenam": (
                        "Waktu ghurub dan moonset selalu memakai refraksi ufuk standar 34' (konstan); "
                        "suhu_c dan tekanan_mbar hanya memengaruhi tinggi_hilal_refraksi_tanpa_dip "
                        "dan tinggi_hilal_mari."
                    ),
                    "definisi_tinggi_hakiki": "Pusat Bulan toposentris tanpa refraksi dan tanpa dip.",
                    "definisi_tinggi_mari": (
                        "Pusat Bulan toposentris dengan refraksi atmosfer Skyfield + koreksi dip semu standar."
                        if refraksi_aktif
                        else None
                    ),
                },
            },
            "waktu": {
                "ijtima_sebelum_utc": ijtima_utc,
                "ijtima_sebelum_lokal": ijtima_lokal,
                "ghurub_utc": ghurub_utc,
                "ghurub_lokal": ghurub_lokal,
                "moonset_terdekat_utc": moonset_utc,
                "moonset_terdekat_lokal": moonset_lokal,
                "umur_bulan_jam": umur_bulan_jam,
                "lag_time_menit": lag_time_menit,
            },
            "geometri_deg": {
                "tinggi_hilal_hakiki": tinggi_hakiki,
                "tinggi_hilal_hakiki_plus_dip": tinggi_hakiki_dip,
                "tinggi_hilal_refraksi_tanpa_dip": tinggi_refraksi,
                "tinggi_hilal_mari": tinggi_mari,
                "tinggi_matahari_hakiki": _to_float(alt_s.degrees, "tinggi_matahari"),
                "total_koreksi_ufuk_ghurub_deg": total_koreksi_ufuk_ghurub_deg,
                "elongasi_geosentris": elong_geo,
                "elongasi_toposentris": elong_topo,
                "azimut_matahari": _to_float(az_s.degrees % 360.0, "azimut_matahari"),
                "azimut_bulan": _to_float(az_m.degrees % 360.0, "azimut_bulan"),
                "semidiameter_matahari": _to_float(sd_sun_deg, "sd_sun"),
                "semidiameter_bulan": _to_float(sd_moon_deg, "sd_moon"),
            },
            "catatan": (
                f"Sumber: {sitasi_model}. "
                f"Refraksi hilal: {status_refraksi}. "
                f"Dip semu standar: {dip:.4f} deg pada elevasi {elev_f} m "
                "(sudah memuat refraksi terestrial rata-rata, bukan dip geometris murni). "
                "Waktu ghurub dan moonset tetap memakai refraksi ufuk standar 34'."
            ),
        }

    def evaluasi_kriteria_mabims(
        self,
        tanggal_lokal: str,
        lat: float,
        lon: float,
        elevasi_m: float = 0.0,
        zona_waktu: str = "Asia/Makassar",
        suhu_c: float | None = None,
        tekanan_mbar: float | None = None,
        mode_tinggi: str = "hakiki",
        mode_elongasi: str = "geosentris",
    ) -> dict[str, Any]:
        """Evaluasi syarat geometris Neo-MABIMS (tinggi >= 3.0 deg, elongasi >= 6.4 deg)."""
        if mode_tinggi not in {"hakiki", "hakiki_dip", "mari"}:
            raise ValueError("mode_tinggi harus salah satu dari: 'hakiki', 'hakiki_dip', 'mari'.")
        if mode_elongasi not in {"geosentris", "toposentris"}:
            raise ValueError("mode_elongasi harus salah satu dari: 'geosentris', 'toposentris'.")
        if mode_tinggi == "mari" and (suhu_c is None or tekanan_mbar is None):
            raise ValueError(
                "mode_tinggi='mari' memerlukan suhu_c dan tekanan_mbar eksplisit "
                "(tidak menggunakan atmosfer standar diam-diam)."
            )

        posisi = self.hitung_posisi_hilal(
            tanggal_lokal=tanggal_lokal,
            lat=lat,
            lon=lon,
            elevasi_m=elevasi_m,
            zona_waktu=zona_waktu,
            suhu_c=suhu_c,
            tekanan_mbar=tekanan_mbar,
        )
        geom = posisi["geometri_deg"]

        peta_tinggi = {
            "hakiki": geom["tinggi_hilal_hakiki"],
            "hakiki_dip": geom["tinggi_hilal_hakiki_plus_dip"],
            "mari": geom["tinggi_hilal_mari"],
        }
        peta_elong = {
            "geosentris": geom["elongasi_geosentris"],
            "toposentris": geom["elongasi_toposentris"],
        }

        tinggi_uji = float(peta_tinggi[mode_tinggi])
        elong_uji = float(peta_elong[mode_elongasi])
        lolos_tinggi = tinggi_uji >= MABIMS_MIN_ALT_DEG
        lolos_elong = elong_uji >= MABIMS_MIN_ELONG_DEG

        umur_jam = posisi["waktu"]["umur_bulan_jam"]
        peringatan_fase = (
            "Umur bulan lebih dari 72 jam; tanggal ini kemungkinan bukan malam hilal muda."
            if (umur_jam is not None and umur_jam > 72.0)
            else None
        )

        posisi["mabims"] = {
            "mode_tinggi_dipakai": mode_tinggi,
            "mode_elongasi_dipakai": mode_elongasi,
            "ambang_tinggi_deg": MABIMS_MIN_ALT_DEG,
            "ambang_elongasi_deg": MABIMS_MIN_ELONG_DEG,
            "nilai_tinggi_uji_deg": tinggi_uji,
            "nilai_elongasi_uji_deg": elong_uji,
            "margin_tinggi_deg": _to_float(tinggi_uji - MABIMS_MIN_ALT_DEG, "margin_tinggi"),
            "margin_elongasi_deg": _to_float(elong_uji - MABIMS_MIN_ELONG_DEG, "margin_elongasi"),
            "memenuhi_ambang_tinggi": lolos_tinggi,
            "memenuhi_ambang_elongasi": lolos_elong,
            "memenuhi_kriteria_geometris": bool(lolos_tinggi and lolos_elong),
            "peringatan_fase": peringatan_fase,
            "catatan_fisis": (
                "Evaluasi murni geometris untuk SATU koordinat pengamat; lolos ambang bukan "
                "jaminan hilal pasti teramati karena awan, polusi cahaya, kontras senja, dan "
                "refraksi lokal tidak dimodelkan. Jangan menyimpulkan penggenapan bulan 30 hari "
                "(istikmal) secara nasional dari satu titik saja, karena dalam skema wilayatul "
                "hukmi Indonesia wilayah paling barat memiliki umur Bulan lebih tua saat ghurub "
                "lokal. Penetapan resmi di Indonesia mengikuti keputusan otoritas terkait."
                f" Sumber: {posisi['meta']['sitasi_model']}."
            ),
        }
        return posisi

    def hitung_arah_kiblat(self, lat: float, lon: float) -> dict[str, Any]:
        """Hitung azimut kiblat great-circle (utara sejati searah jarum jam) dan jarak bola Bumi."""
        lat_f, lon_f, _ = _validate_coords(lat, lon, 0.0)
        phi1 = math.radians(lat_f)
        phi2 = math.radians(KABAH_LAT_DEG)
        dphi = math.radians(KABAH_LAT_DEG - lat_f)
        dlam = math.radians(KABAH_LON_DEG - lon_f)

        sin_dphi = math.sin(0.5 * dphi)
        sin_dlam = math.sin(0.5 * dlam)
        a = sin_dphi * sin_dphi + math.cos(phi1) * math.cos(phi2) * sin_dlam * sin_dlam
        a = min(1.0, max(0.0, a))
        c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
        jarak_km = _to_float(MEAN_EARTH_RADIUS_KM * c, "jarak_km")

        if jarak_km < 0.01:
            azimut_deg: float | None = None
            catatan = "Lokasi berada tepat di sekitar Ka'bah; arah azimut tidak terdefinisi."
        else:
            y = math.sin(dlam) * math.cos(phi2)
            x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlam)
            azimut_deg = _to_float((math.degrees(math.atan2(y, x)) + 360.0) % 360.0, "azimut_deg")
            catatan = (
                "Dihitung dengan model bola Bumi (mean radius 6371.0088 km), bukan ellipsoid WGS84. "
                "Arah relatif terhadap utara sejati (true north); belum dikoreksi deklinasi magnetik kompas."
            )

        sitasi_model = (
            f"falak-ephemeris-mcp v{MODEL_VERSION} | model bola Bumi "
            f"(R={MEAN_EARTH_RADIUS_KM} km, non-WGS84)"
        )

        return {
            "status": "ok",
            "meta": {
                "model_version": MODEL_VERSION,
                "model_bumi": "spherical_great_circle",
                "radius_bumi_km": MEAN_EARTH_RADIUS_KM,
                "sitasi_model": sitasi_model,
                "referensi_kabah": {
                    "lat_deg": KABAH_LAT_DEG,
                    "lon_deg": KABAH_LON_DEG,
                },
                "lokasi": {
                    "lat_deg": lat_f,
                    "lon_deg": lon_f,
                },
            },
            "azimut_dari_utara_sejati_deg": azimut_deg,
            "jarak_km": jarak_km,
            "catatan": f"{catatan} Sumber: {sitasi_model}.",
        }
