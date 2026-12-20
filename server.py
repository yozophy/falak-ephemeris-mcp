"""Wrapper MCP stdio tipis untuk mesin falak lokal (falak_core.py)."""

from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from falak_core import KERNEL_SAFE_RANGE_LABEL, MODEL_VERSION, FalakEngine

mcp = MCPServer(
    name="falak-ephemeris-mcp",
    version=MODEL_VERSION,
    log_level="WARNING",
    instructions=(
        "Server kalkulasi falak deterministik berbasis kernel efemeris lokal JPL DE421 "
        f"(model_version {MODEL_VERSION}, rentang aman {KERNEL_SAFE_RANGE_LABEL}). "
        "Saat menyampaikan hasil perhitungan, ikuti aturan berikut: "
        "(1) selalu sertakan nilai meta.sitasi_model (untuk ijtima/hilal/MABIMS berisi "
        "de421.bsp, rentang aman, dan model_version; untuk kiblat hanya model_version dan "
        "model bola Bumi karena tidak memakai kernel efemeris); "
        "(2) selalu sebutkan sistem referensi (geosentris vs toposentris), "
        "status_refraksi_hilal, dan koreksi dip semu standar; "
        "(3) gunakan nilai total_koreksi_ufuk_ghurub_deg saat menjelaskan tinggi Matahari "
        "pada ghurub — jangan menjumlahkan ulang angka komponen yang sudah dibulatkan; "
        "(4) jangan menyimpulkan penggenapan bulan 30 hari (istikmal) secara nasional hanya "
        "dari hasil satu koordinat pengamat, karena dalam skema wilayatul hukmi Indonesia "
        "titik paling barat memiliki umur Bulan lebih tua saat ghurub lokal; "
        "(5) tegaskan bahwa lolos ambang geometris MABIMS bukan jaminan hilal pasti teramati "
        "secara optis dan bukan penetapan resmi awal bulan Hijriah."
    ),
)

_engine: FalakEngine | None = None


def _get_engine() -> FalakEngine:
    """Muat kernel de421.bsp sekali saja dan gunakan ulang selama proses berjalan."""
    global _engine
    if _engine is None:
        _engine = FalakEngine()
    return _engine


@mcp.tool()
def cari_ijtima(
    tahun: int,
    bulan: int,
    zona_waktu: str = "Asia/Makassar",
) -> dict[str, Any]:
    """Cari waktu konjungsi astronomis (ijtima') geosentris dalam satu bulan Masehi lokal.

    Gunakan hanya untuk mencari momen selisih bujur ekliptika Bulan-Matahari = 0 derajat.
    Jangan gunakan hasil ini sebagai penetapan resmi awal bulan Hijriah.
    """
    try:
        return _get_engine().cari_ijtima(tahun=tahun, bulan=bulan, zona_waktu=zona_waktu)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def hitung_posisi_hilal(
    tanggal_lokal: str,
    lat: float,
    lon: float,
    elevasi_m: float = 0.0,
    zona_waktu: str = "Asia/Makassar",
    suhu_c: float | None = None,
    tekanan_mbar: float | None = None,
) -> dict[str, Any]:
    """Hitung posisi Matahari dan Bulan saat ghurub lokal beserta parameter fisik terkait.

    tanggal_lokal wajib berformat ISO 'YYYY-MM-DD'.
    suhu_c dan tekanan_mbar wajib diisi keduanya atau dikosongkan keduanya; jika kosong,
    refraksi hilal tidak diaktifkan dan tinggi mar'i bernilai null. Waktu ghurub dan
    moonset selalu memakai refraksi ufuk standar 34' (konstan).
    """
    try:
        return _get_engine().hitung_posisi_hilal(
            tanggal_lokal=tanggal_lokal,
            lat=lat,
            lon=lon,
            elevasi_m=elevasi_m,
            zona_waktu=zona_waktu,
            suhu_c=suhu_c,
            tekanan_mbar=tekanan_mbar,
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def evaluasi_kriteria_mabims(
    tanggal_lokal: str,
    lat: float,
    lon: float,
    elevasi_m: float = 0.0,
    zona_waktu: str = "Asia/Makassar",
    suhu_c: float | None = None,
    tekanan_mbar: float | None = None,
    mode_tinggi: Literal["hakiki", "hakiki_dip", "mari"] = "hakiki",
    mode_elongasi: Literal["geosentris", "toposentris"] = "geosentris",
) -> dict[str, Any]:
    """Evaluasi kriteria geometris Neo-MABIMS (tinggi >= 3.0 deg, elongasi >= 6.4 deg).

    Jika mode_tinggi='mari', parameter suhu_c dan tekanan_mbar wajib diisi eksplisit.
    Evaluasi berlaku untuk satu koordinat; jangan simpulkan istikmal nasional dari
    satu titik saja. Cuaca, polusi cahaya, dan kontras senja tidak dimodelkan.
    """
    try:
        return _get_engine().evaluasi_kriteria_mabims(
            tanggal_lokal=tanggal_lokal,
            lat=lat,
            lon=lon,
            elevasi_m=elevasi_m,
            zona_waktu=zona_waktu,
            suhu_c=suhu_c,
            tekanan_mbar=tekanan_mbar,
            mode_tinggi=mode_tinggi,
            mode_elongasi=mode_elongasi,
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def hitung_arah_kiblat(lat: float, lon: float) -> dict[str, Any]:
    """Hitung azimut arah kiblat (utara sejati searah jarum jam) dan jarak great-circle.

    Menggunakan model bola Bumi (radius rata-rata 6371.0088 km), bukan ellipsoid WGS84.
    Belum termasuk koreksi deklinasi magnetik kompas.
    """
    try:
        return _get_engine().hitung_arah_kiblat(lat=lat, lon=lon)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


if __name__ == "__main__":
    # Gagal langsung saat startup jika file kernel data/de421.bsp belum tersedia.
    _get_engine()
    mcp.run(transport="stdio")
