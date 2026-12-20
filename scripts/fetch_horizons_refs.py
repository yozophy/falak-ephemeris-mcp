"""Ambil data pembanding mentah NASA JPL Horizons (offline fixture untuk pytest)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from falak_core import FalakEngine  # noqa: E402

HORIZONS_API_URL = "https://ssd.jpl.nasa.gov/api/horizons.api"
TARGET_DATE = "2026-03-19"
FIXTURE_PATH = PROJECT_ROOT / "tests" / "fixtures" / f"horizons_{TARGET_DATE}.json"

# Sama persis dengan konstanta uji di tests/test_physics.py.
CITIES: dict[str, tuple[float, float, float, str]] = {
    "jakarta": (-6.2088, 106.8456, 0.0, "Asia/Jakarta"),
    "banjarmasin": (-3.3194, 114.5908, 0.0, "Asia/Makassar"),
    "jayapura": (-2.5337, 140.7181, 0.0, "Asia/Jayapura"),
}


def _utc_iso_to_jd(iso_utc: str) -> float:
    dt = datetime.fromisoformat(iso_utc)
    if dt.tzinfo is None:
        raise ValueError(f"Timestamp harus timezone-aware: {iso_utc}")
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    return 2440587.5 + (dt.astimezone(timezone.utc) - epoch).total_seconds() / 86400.0


def _build_params(
    command: str,
    center: str,
    jd_ut: float,
    quantities: str,
    site_coord: str | None = None,
) -> dict[str, str]:
    params = {
        "format": "json",
        "COMMAND": f"'{command}'",
        "OBJ_DATA": "'NO'",
        "MAKE_EPHEM": "'YES'",
        "EPHEM_TYPE": "'OBSERVER'",
        "CENTER": f"'{center}'",
        "TLIST": f"'{jd_ut:.10f}'",
        "QUANTITIES": f"'{quantities}'",
        "APPARENT": "'AIRLESS'",
        "ANG_FORMAT": "'DEG'",
        "CSV_FORMAT": "'YES'",
    }
    if site_coord is not None:
        params["COORD_TYPE"] = "'GEODETIC'"
        params["SITE_COORD"] = f"'{site_coord}'"
    return params


def _fetch_horizons(params: dict[str, str]) -> dict[str, Any]:
    url = f"{HORIZONS_API_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "falak-ephemeris-mcp/0.1.0 (validation-script)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} dari JPL Horizons: {body[:400]}") from exc

    if "error" in payload:
        raise RuntimeError(f"Error dari JPL Horizons: {payload['error']}")
    if "result" not in payload:
        raise RuntimeError(f"Respons tanpa field 'result': {list(payload.keys())}")

    return {
        "query_url": url,
        "signature": payload.get("signature"),
        "raw_result": payload["result"],
    }


def _summarize_result(raw_result: str) -> dict[str, Any]:
    lines = raw_result.splitlines()
    meta_lines = [
        line.strip()
        for line in lines
        if any(
            line.strip().startswith(prefix)
            for prefix in ("Ephemeris", "Target body name:", "Center body name:", "Center geodetic:")
        )
    ]
    soe_idx = next((i for i, line in enumerate(lines) if line.strip() == "$$SOE"), None)
    eoe_idx = next((i for i, line in enumerate(lines) if line.strip() == "$$EOE"), None)

    header_line = None
    rows: list[str] = []
    if soe_idx is not None and eoe_idx is not None and eoe_idx > soe_idx:
        rows = [line.strip() for line in lines[soe_idx + 1 : eoe_idx] if line.strip()]
        for back in range(soe_idx - 1, -1, -1):
            if "Date__" in lines[back]:
                header_line = lines[back].strip()
                break

    return {
        "meta_lines": meta_lines,
        "csv_header": header_line,
        "rows": rows,
    }


def main() -> None:
    engine = FalakEngine()
    queried_at = datetime.now(timezone.utc).isoformat()
    fixture: dict[str, Any] = {
        "source": "NASA JPL Horizons REST API (https://ssd.jpl.nasa.gov/api/horizons.api)",
        "queried_at_utc": queried_at,
        "tanggal_lokal": TARGET_DATE,
        "note": (
            "Respons mentah JPL Horizons disimpan tanpa menyertakan angka sudut dari falak_core.py. "
            "falak_core.py hanya dipakai untuk menyediakan stempel waktu ghurub_utc evaluasi."
        ),
        "cities": {},
    }

    for city, (lat, lon, elev_m, tz) in CITIES.items():
        pos = engine.hitung_posisi_hilal(
            tanggal_lokal=TARGET_DATE,
            lat=lat,
            lon=lon,
            elevasi_m=elev_m,
            zona_waktu=tz,
        )
        ghurub_utc = pos["waktu"]["ghurub_utc"]
        jd_ut = _utc_iso_to_jd(ghurub_utc)
        # Horizons SITE_COORD berurutan: bujur timur (+), lintang utara (+), elevasi (km).
        site_coord = f"{lon},{lat},{elev_m / 1000.0}"

        print(f"\n=== {city.upper()} | ghurub_utc={ghurub_utc} | JD(UT)={jd_ut:.10f} ===")
        queries = {
            "sun_topo": _build_params("10", "coord@399", jd_ut, "4", site_coord=site_coord),
            "moon_topo": _build_params("301", "coord@399", jd_ut, "4,23", site_coord=site_coord),
            "moon_geo": _build_params("301", "500@399", jd_ut, "23"),
        }

        city_data: dict[str, Any] = {
            "lat_deg": lat,
            "lon_deg": lon,
            "elevasi_m": elev_m,
            "zona_waktu": tz,
            "ghurub_utc": ghurub_utc,
            "jd_ut": jd_ut,
            "site_coord": site_coord,
            "horizons": {},
        }

        for label, params in queries.items():
            res = _fetch_horizons(params)
            city_data["horizons"][label] = res
            summary = _summarize_result(res["raw_result"])
            print(f"[{label}]")
            for ml in summary["meta_lines"]:
                print(f"  {ml}")
            print(f"  HEADER: {summary['csv_header']}")
            for row in summary["rows"]:
                print(f"  ROW:    {row}")
            time.sleep(0.5)

        geom = pos["geometri_deg"]
        print(
            "  [falak_core lokal — tidak disimpan ke fixture]\n"
            f"    sun  az={geom['azimut_matahari']:.6f}, el={geom['tinggi_matahari_hakiki']:.6f}\n"
            f"    moon az={geom['azimut_bulan']:.6f}, el={geom['tinggi_hilal_hakiki']:.6f}, "
            f"elong_topo={geom['elongasi_toposentris']:.6f}, elong_geo={geom['elongasi_geosentris']:.6f}"
        )

        fixture["cities"][city] = city_data

    FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_PATH.write_text(json.dumps(fixture, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nTersimpan ke: {FIXTURE_PATH}")


if __name__ == "__main__":
    main()
