"""Pengujian konsistensi fisis, tipe data JSON native, dan validasi input falak_core."""

from datetime import datetime, timedelta
import json
import math

import numpy as np
import pytest

from falak_core import (
    KABAH_LAT_DEG,
    KABAH_LON_DEG,
    MABIMS_MIN_ALT_DEG,
    MABIMS_MIN_ELONG_DEG,
    FalakEngine,
)

# Koordinat uji perwakilan WIB, WITA, WIT.
JAKARTA = (-6.2088, 106.8456, "Asia/Jakarta")
BANJARMASIN = (-3.3194, 114.5908, "Asia/Makassar")
JAYAPURA = (-2.5337, 140.7181, "Asia/Jayapura")


def _assert_json_native(value: object) -> None:
    """Pastikan seluruh struktur bebas tipe NumPy dan angka non-finite."""
    if isinstance(value, dict):
        for item in value.values():
            _assert_json_native(item)
        return
    if isinstance(value, list):
        for item in value:
            _assert_json_native(item)
        return
    assert not isinstance(value, (np.floating, np.integer, np.bool_))
    if isinstance(value, float):
        assert math.isfinite(value)


@pytest.fixture(scope="module")
def engine() -> FalakEngine:
    return FalakEngine()


def test_missing_kernel_raises_file_not_found(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        FalakEngine(tmp_path / "tidak_ada.bsp")


def test_cari_ijtima_2026_03_consistency(engine: FalakEngine) -> None:
    res = engine.cari_ijtima(2026, 3, "Asia/Makassar")
    _assert_json_native(res)
    json.dumps(res, allow_nan=False)

    assert res["status"] == "ok"
    assert res["jumlah_ijtima"] >= 1

    ev = res["daftar_ijtima"][0]
    dt_utc = datetime.fromisoformat(ev["ijtima_utc"])
    dt_lokal = datetime.fromisoformat(ev["ijtima_lokal"])
    assert dt_lokal.utcoffset() == timedelta(hours=8)
    assert abs((dt_lokal - dt_utc).total_seconds()) < 1e-6

    diff = abs(ev["bujur_ekliptika_matahari_deg"] - ev["bujur_ekliptika_bulan_deg"]) % 360.0
    diff = min(diff, 360.0 - diff)
    assert diff < 1e-4


def test_hilal_three_timezones_sunset_order(engine: FalakEngine) -> None:
    hasil = {}
    for nama, (lat, lon, tz) in [
        ("jakarta", JAKARTA),
        ("banjarmasin", BANJARMASIN),
        ("jayapura", JAYAPURA),
    ]:
        res = engine.hitung_posisi_hilal("2026-03-19", lat, lon, 0.0, tz)
        _assert_json_native(res)
        json.dumps(res, allow_nan=False)
        hasil[nama] = res

    t_jkt = datetime.fromisoformat(hasil["jakarta"]["waktu"]["ghurub_utc"])
    t_bjm = datetime.fromisoformat(hasil["banjarmasin"]["waktu"]["ghurub_utc"])
    t_jyp = datetime.fromisoformat(hasil["jayapura"]["waktu"]["ghurub_utc"])
    assert t_jyp < t_bjm < t_jkt

    assert datetime.fromisoformat(hasil["jakarta"]["waktu"]["ghurub_lokal"]).utcoffset() == timedelta(hours=7)
    assert datetime.fromisoformat(hasil["banjarmasin"]["waktu"]["ghurub_lokal"]).utcoffset() == timedelta(hours=8)
    assert datetime.fromisoformat(hasil["jayapura"]["waktu"]["ghurub_lokal"]).utcoffset() == timedelta(hours=9)

    # Tanpa input suhu dan tekanan, refraksi hilal harus tidak aktif dan bernilai null.
    meta_atm = hasil["banjarmasin"]["meta"]["asumsi_fisis"]
    geom = hasil["banjarmasin"]["geometri_deg"]
    assert meta_atm["refraksi_hilal_aktif"] is False
    assert geom["tinggi_hilal_refraksi_tanpa_dip"] is None
    assert geom["tinggi_hilal_mari"] is None
    assert geom["elongasi_geosentris"] != geom["elongasi_toposentris"]


def test_hilal_refraction_and_dip(engine: FalakEngine) -> None:
    lat, lon, tz = BANJARMASIN
    elev_m = 1300.0
    res = engine.hitung_posisi_hilal(
        "2026-03-19",
        lat,
        lon,
        elevasi_m=elev_m,
        zona_waktu=tz,
        suhu_c=28.0,
        tekanan_mbar=1010.0,
    )
    _assert_json_native(res)
    expected_dip = (1.76 / 60.0) * math.sqrt(elev_m)
    dip_out = res["meta"]["asumsi_fisis"]["kerendahan_ufuk_dip_deg"]
    geom = res["geometri_deg"]

    assert math.isclose(dip_out, expected_dip, abs_tol=1e-9)
    assert math.isclose(
        geom["tinggi_hilal_hakiki_plus_dip"] - geom["tinggi_hilal_hakiki"],
        expected_dip,
        abs_tol=1e-9,
    )
    assert res["meta"]["asumsi_fisis"]["refraksi_hilal_aktif"] is True
    assert geom["tinggi_hilal_refraksi_tanpa_dip"] > geom["tinggi_hilal_hakiki"]
    assert math.isclose(
        geom["tinggi_hilal_mari"] - geom["tinggi_hilal_refraksi_tanpa_dip"],
        expected_dip,
        abs_tol=1e-9,
    )


def test_mabims_margin_and_mode_mari_validation(engine: FalakEngine) -> None:
    lat, lon, tz = BANJARMASIN
    res = engine.evaluasi_kriteria_mabims("2026-03-19", lat, lon, 0.0, tz)
    _assert_json_native(res)
    m = res["mabims"]
    assert math.isclose(m["margin_tinggi_deg"], m["nilai_tinggi_uji_deg"] - MABIMS_MIN_ALT_DEG, abs_tol=1e-9)
    assert math.isclose(m["margin_elongasi_deg"], m["nilai_elongasi_uji_deg"] - MABIMS_MIN_ELONG_DEG, abs_tol=1e-9)
    assert m["memenuhi_kriteria_geometris"] is (m["memenuhi_ambang_tinggi"] and m["memenuhi_ambang_elongasi"])

    with pytest.raises(ValueError, match="mode_tinggi='mari'"):
        engine.evaluasi_kriteria_mabims("2026-03-19", lat, lon, 0.0, tz, mode_tinggi="mari")

    res_mari = engine.evaluasi_kriteria_mabims(
        "2026-03-19",
        lat,
        lon,
        0.0,
        tz,
        suhu_c=28.0,
        tekanan_mbar=1010.0,
        mode_tinggi="mari",
        mode_elongasi="toposentris",
    )
    _assert_json_native(res_mari)
    assert res_mari["mabims"]["nilai_tinggi_uji_deg"] == res_mari["geometri_deg"]["tinggi_hilal_mari"]
    assert res_mari["mabims"]["nilai_elongasi_uji_deg"] == res_mari["geometri_deg"]["elongasi_toposentris"]


def test_kiblat_special_cases(engine: FalakEngine) -> None:
    di_kabah = engine.hitung_arah_kiblat(KABAH_LAT_DEG, KABAH_LON_DEG)
    _assert_json_native(di_kabah)
    assert di_kabah["jarak_km"] < 0.01
    assert di_kabah["azimut_dari_utara_sejati_deg"] is None

    utara_kabah = engine.hitung_arah_kiblat(30.0, KABAH_LON_DEG)
    assert math.isclose(utara_kabah["azimut_dari_utara_sejati_deg"], 180.0, abs_tol=1e-9)

    selatan_kabah = engine.hitung_arah_kiblat(10.0, KABAH_LON_DEG)
    assert math.isclose(selatan_kabah["azimut_dari_utara_sejati_deg"], 0.0, abs_tol=1e-9)

    bjm = engine.hitung_arah_kiblat(BANJARMASIN[0], BANJARMASIN[1])
    assert 270.0 < bjm["azimut_dari_utara_sejati_deg"] < 315.0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"lat": 91.0, "lon": 114.59},
        {"lat": -91.0, "lon": 114.59},
        {"lat": -3.32, "lon": 181.0},
        {"lat": True, "lon": 114.59},
    ],
)
def test_invalid_coordinates_raise(engine: FalakEngine, kwargs: dict) -> None:
    with pytest.raises(ValueError):
        engine.hitung_arah_kiblat(**kwargs)


def test_invalid_inputs_and_kernel_bounds(engine: FalakEngine) -> None:
    with pytest.raises(ValueError):
        engine.cari_ijtima(2026, 13, "Asia/Makassar")
    with pytest.raises(ValueError):
        engine.cari_ijtima(2026, True, "Asia/Makassar")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        engine.cari_ijtima(1890, 1, "UTC")
    with pytest.raises(ValueError):
        engine.cari_ijtima(2060, 1, "UTC")
    with pytest.raises(ValueError):
        engine.hitung_posisi_hilal("2026-03-19", -3.32, 114.59, elevasi_m=-5.0)
    with pytest.raises(ValueError):
        engine.hitung_posisi_hilal("19-03-2026", -3.32, 114.59)
    with pytest.raises(ValueError):
        engine.hitung_posisi_hilal("2026-03-19", -3.32, 114.59, zona_waktu="Mars/Olympus")
    with pytest.raises(ValueError):
        engine.hitung_posisi_hilal("2026-03-19", -3.32, 114.59, suhu_c=28.0, tekanan_mbar=None)
    # Lintang kutub pada solstis musim panas tidak mengalami ghurub.
    with pytest.raises(ValueError, match="ghurub"):
        engine.hitung_posisi_hilal("2026-06-21", 80.0, 0.0, zona_waktu="UTC")
def test_sunset_correction_metadata_and_single_point_warning(engine: FalakEngine) -> None:
    from falak_core import KERNEL_SAFE_RANGE_LABEL, STANDARD_HORIZON_REFRACTION_DEG

    lat, lon, tz = BANJARMASIN
    res = engine.evaluasi_kriteria_mabims("2026-03-19", lat, lon, elevasi_m=250.0, zona_waktu=tz)
    geom = res["geometri_deg"]
    dip = res["meta"]["asumsi_fisis"]["kerendahan_ufuk_dip_deg"]

    expected_corr = STANDARD_HORIZON_REFRACTION_DEG + geom["semidiameter_matahari"] + dip
    assert math.isclose(geom["total_koreksi_ufuk_ghurub_deg"], expected_corr, abs_tol=1e-9)
    assert math.isclose(
        geom["tinggi_matahari_hakiki"] + geom["total_koreksi_ufuk_ghurub_deg"],
        0.0,
        abs_tol=1e-6,
    )
    assert res["meta"]["rentang_aman_kernel"] == KERNEL_SAFE_RANGE_LABEL
    assert "semu" in res["meta"]["asumsi_fisis"]["definisi_dip"].lower()
    assert "istikmal" in res["mabims"]["catatan_fisis"].lower()
    assert "satu titik" in res["mabims"]["catatan_fisis"].lower()
    assert "de421.bsp" in res["meta"]["sitasi_model"]
    assert "nonaktif" in res["meta"]["asumsi_fisis"]["status_refraksi_hilal"]
    assert "dip semu" in res["catatan"].lower()

    kiblat = engine.hitung_arah_kiblat(lat, lon)
    assert "de421.bsp" not in kiblat["meta"]["sitasi_model"]
    assert "non-WGS84" in kiblat["meta"]["sitasi_model"]


def _parse_horizons_csv_row(raw_result: str) -> dict[str, str]:
    """Ambil tepat satu baris data CSV di antara $$SOE dan $$EOE berdasarkan nama header."""
    lines = raw_result.splitlines()
    soe_idx = next((i for i, ln in enumerate(lines) if ln.strip() == "$$SOE"), None)
    eoe_idx = next((i for i, ln in enumerate(lines) if ln.strip() == "$$EOE"), None)
    assert soe_idx is not None and eoe_idx is not None and eoe_idx > soe_idx

    header_line = next(
        (lines[i].strip() for i in range(soe_idx - 1, -1, -1) if "Date__" in lines[i]),
        None,
    )
    assert header_line is not None

    data_lines = [ln.strip() for ln in lines[soe_idx + 1 : eoe_idx] if ln.strip()]
    assert len(data_lines) == 1

    headers = [h.strip() for h in header_line.split(",")]
    values = [v.strip() for v in data_lines[0].split(",")]
    assert len(headers) == len(values)
    return dict(zip(headers, values))


def _az_diff_deg(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def test_external_reference_jpl_horizons(engine: FalakEngine) -> None:
    """Validasi silang airless terhadap fixture offline NASA JPL Horizons (DE441)."""
    from pathlib import Path

    fixture_path = Path(__file__).resolve().parent / "fixtures" / "horizons_2026-03-19.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    target_date = fixture["tanggal_lokal"]

    # Toleransi 1e-4 deg (0.36"):
    # - az aktual <= 2e-6 deg (0.007"), el aktual <= 2.7e-5 deg (0.097")
    # - elongasi S-O-T Horizons dibulatkan 4 desimal (galat kuantisasi maks 5e-5 deg).
    tol_deg = 1e-4

    assert set(fixture["cities"]) == {"jakarta", "banjarmasin", "jayapura"}
    for city_name, ref in fixture["cities"].items():
        pos = engine.hitung_posisi_hilal(
            tanggal_lokal=target_date,
            lat=ref["lat_deg"],
            lon=ref["lon_deg"],
            elevasi_m=ref["elevasi_m"],
            zona_waktu=ref["zona_waktu"],
        )
        assert pos["waktu"]["ghurub_utc"] == ref["ghurub_utc"], city_name
        geom = pos["geometri_deg"]

        sun_raw = ref["horizons"]["sun_topo"]["raw_result"]
        moon_topo_raw = ref["horizons"]["moon_topo"]["raw_result"]
        moon_geo_raw = ref["horizons"]["moon_geo"]["raw_result"]
        for raw in (sun_raw, moon_topo_raw, moon_geo_raw):
            assert "DE441" in raw, city_name

        sun_row = _parse_horizons_csv_row(sun_raw)
        moon_topo_row = _parse_horizons_csv_row(moon_topo_raw)
        moon_geo_row = _parse_horizons_csv_row(moon_geo_raw)

        assert moon_topo_row["/r"] == "/T", city_name
        assert moon_geo_row["/r"] == "/T", city_name

        assert _az_diff_deg(geom["azimut_matahari"], float(sun_row["Azi_(a-app)"])) <= tol_deg
        assert math.isclose(
            geom["tinggi_matahari_hakiki"], float(sun_row["Elev_(a-app)"]), abs_tol=tol_deg
        )
        assert _az_diff_deg(geom["azimut_bulan"], float(moon_topo_row["Azi_(a-app)"])) <= tol_deg
        assert math.isclose(
            geom["tinggi_hilal_hakiki"], float(moon_topo_row["Elev_(a-app)"]), abs_tol=tol_deg
        )
        assert math.isclose(
            geom["elongasi_toposentris"], float(moon_topo_row["S-O-T"]), abs_tol=tol_deg
        )
        assert math.isclose(
            geom["elongasi_geosentris"], float(moon_geo_row["S-O-T"]), abs_tol=tol_deg
        )

