"""Pengujian integrasi handshake stdio penuh melalui subproses klien MCP."""

import asyncio
import json
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from falak_core import KERNEL_SAFE_RANGE_LABEL, MODEL_VERSION

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = PROJECT_ROOT / "server.py"

EXPECTED_TOOLS = {
    "cari_ijtima",
    "hitung_posisi_hilal",
    "evaluasi_kriteria_mabims",
    "hitung_arah_kiblat",
}


async def _run_stdio_roundtrip(errlog_path: Path) -> None:
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT)],
        cwd=PROJECT_ROOT,
    )

    with errlog_path.open("w", encoding="utf-8") as errlog_file:
        async with stdio_client(server_params, errlog=errlog_file) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init_res = await session.initialize()
                assert init_res.server_info.name == "falak-ephemeris-mcp"
                assert init_res.server_info.version == MODEL_VERSION
                assert init_res.instructions is not None
                for marker in (
                    "de421.bsp",
                    KERNEL_SAFE_RANGE_LABEL,
                    "total_koreksi_ufuk_ghurub_deg",
                    "istikmal",
                ):
                    assert marker in init_res.instructions

                tools_res = await session.list_tools()
                assert {t.name for t in tools_res.tools} == EXPECTED_TOOLS

                # Happy path 1: evaluasi Neo-MABIMS (Banjarmasin, 2026-03-19)
                mabims_res = await session.call_tool(
                    "evaluasi_kriteria_mabims",
                    {
                        "tanggal_lokal": "2026-03-19",
                        "lat": -3.3194,
                        "lon": 114.5908,
                        "elevasi_m": 0.0,
                        "zona_waktu": "Asia/Makassar",
                    },
                )
                assert mabims_res.is_error is False
                assert mabims_res.result_type == "complete"
                mabims_data = json.loads(mabims_res.content[0].text)
                assert mabims_data == mabims_res.structured_content
                assert mabims_data["meta"]["ephemeris"] == "de421.bsp"
                assert mabims_data["meta"]["rentang_aman_kernel"] == KERNEL_SAFE_RANGE_LABEL
                assert mabims_data["mabims"]["memenuhi_kriteria_geometris"] is False
                assert isinstance(
                    mabims_data["geometri_deg"]["total_koreksi_ufuk_ghurub_deg"], float
                )

                # Happy path 2: arah kiblat Banjarmasin
                kiblat_res = await session.call_tool(
                    "hitung_arah_kiblat",
                    {"lat": -3.3194, "lon": 114.5908},
                )
                assert kiblat_res.is_error is False
                kiblat_data = json.loads(kiblat_res.content[0].text)
                assert kiblat_data == kiblat_res.structured_content
                assert 270.0 < kiblat_data["azimut_dari_utara_sejati_deg"] < 315.0

                # Error path 1: koordinat di luar domain -> is_error=True dengan pesan asli
                bad_lat = await session.call_tool(
                    "hitung_arah_kiblat",
                    {"lat": 95.0, "lon": 114.5908},
                )
                assert bad_lat.is_error is True
                assert "lat harus di antara -90 dan 90" in bad_lat.content[0].text

                # Error path 2: mode_tinggi='mari' tanpa atmosfer eksplisit
                bad_mari = await session.call_tool(
                    "evaluasi_kriteria_mabims",
                    {
                        "tanggal_lokal": "2026-03-19",
                        "lat": -3.3194,
                        "lon": 114.5908,
                        "mode_tinggi": "mari",
                    },
                )
                assert bad_mari.is_error is True
                assert "mode_tinggi='mari'" in bad_mari.content[0].text


def test_stdio_handshake_and_tool_roundtrip(tmp_path: Path) -> None:
    errlog_path = tmp_path / "stdio_stderr.log"
    asyncio.run(asyncio.wait_for(_run_stdio_roundtrip(errlog_path), timeout=30.0))
