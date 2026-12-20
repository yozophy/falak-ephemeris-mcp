"""Pengujian lapisan wrapper MCP (registrasi tool, skema, output JSON, dan ToolError)."""

import asyncio
import json

from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
import pytest

import server

EXPECTED_TOOLS = {
    "cari_ijtima",
    "hitung_posisi_hilal",
    "evaluasi_kriteria_mabims",
    "hitung_arah_kiblat",
}


def _call_tool(name: str, arguments: dict):
    return asyncio.run(server.mcp.call_tool(name, arguments))


def test_list_tools_registered_with_schema() -> None:
    tools = asyncio.run(server.mcp.list_tools())
    assert len(tools) == 4
    assert {t.name for t in tools} == EXPECTED_TOOLS

    for tool in tools:
        assert isinstance(tool.description, str) and tool.description.strip()
        assert tool.input_schema.get("type") == "object"
        assert "properties" in tool.input_schema
        assert len(tool.input_schema.get("required", [])) >= 2


def test_engine_loaded_once_as_singleton() -> None:
    eng1 = server._get_engine()
    eng2 = server._get_engine()
    assert eng1 is eng2


@pytest.mark.parametrize(
    ("tool_name", "args", "check"),
    [
        (
            "cari_ijtima",
            {"tahun": 2026, "bulan": 3, "zona_waktu": "Asia/Makassar"},
            lambda d: d["jumlah_ijtima"] >= 1 and d["meta"]["ephemeris"] == "de421.bsp",
        ),
        (
            "hitung_posisi_hilal",
            {"tanggal_lokal": "2026-03-19", "lat": -3.3194, "lon": 114.5908},
            lambda d: (
                d["meta"]["asumsi_fisis"]["refraksi_hilal_aktif"] is False
                and d["geometri_deg"]["tinggi_hilal_mari"] is None
            ),
        ),
        (
            "evaluasi_kriteria_mabims",
            {
                "tanggal_lokal": "2026-03-19",
                "lat": -3.3194,
                "lon": 114.5908,
                "suhu_c": 28.0,
                "tekanan_mbar": 1010.0,
                "mode_tinggi": "mari",
                "mode_elongasi": "toposentris",
            },
            lambda d: (
                d["mabims"]["mode_tinggi_dipakai"] == "mari"
                and d["mabims"]["mode_elongasi_dipakai"] == "toposentris"
                and isinstance(d["mabims"]["memenuhi_kriteria_geometris"], bool)
            ),
        ),
        (
            "hitung_arah_kiblat",
            {"lat": -3.3194, "lon": 114.5908},
            lambda d: (
                isinstance(d["azimut_dari_utara_sejati_deg"], float)
                and 270.0 < d["azimut_dari_utara_sejati_deg"] < 315.0
            ),
        ),
    ],
)
def test_tool_call_happy_paths(tool_name: str, args: dict, check) -> None:
    res = _call_tool(tool_name, args)
    assert res.is_error is False
    assert res.result_type == "complete"
    assert len(res.content) == 1

    payload_text = json.loads(res.content[0].text)
    assert payload_text == res.structured_content
    assert payload_text["status"] == "ok"
    assert check(payload_text)


@pytest.mark.parametrize(
    ("tool_name", "args", "expected_msg"),
    [
        (
            "hitung_arah_kiblat",
            {"lat": 95.0, "lon": 114.5908},
            "lat harus di antara -90 dan 90",
        ),
        (
            "evaluasi_kriteria_mabims",
            {
                "tanggal_lokal": "2026-03-19",
                "lat": -3.3194,
                "lon": 114.5908,
                "mode_tinggi": "mari",
            },
            "mode_tinggi='mari'",
        ),
        (
            "hitung_posisi_hilal",
            {"tanggal_lokal": "19-03-2026", "lat": -3.3194, "lon": 114.5908},
            "YYYY-MM-DD",
        ),
        (
            "hitung_posisi_hilal",
            {
                "tanggal_lokal": "2026-03-19",
                "lat": -3.3194,
                "lon": 114.5908,
                "suhu_c": 28.0,
            },
            "suhu_c dan tekanan_mbar",
        ),
        (
            "cari_ijtima",
            {"tahun": 2060, "bulan": 1, "zona_waktu": "UTC"},
            "de421.bsp",
        ),
        (
            "cari_ijtima",
            {"tahun": 2026, "bulan": 13, "zona_waktu": "Asia/Makassar"},
            "bulan harus integer 1 s.d. 12",
        ),
        (
            "cari_ijtima",
            {"tahun": 2026, "bulan": 3, "zona_waktu": "Mars/Olympus"},
            "zona_waktu tidak dikenali",
        ),
    ],
)
def test_tool_call_invalid_domain_raises_tool_error(
    tool_name: str, args: dict, expected_msg: str
) -> None:
    with pytest.raises(ToolError) as exc_info:
        _call_tool(tool_name, args)
    assert not isinstance(exc_info.value, UnexpectedToolError)
    assert expected_msg in str(exc_info.value)


def test_tool_call_invalid_literal_rejected() -> None:
    with pytest.raises(ToolError) as exc_info:
        _call_tool(
            "evaluasi_kriteria_mabims",
            {
                "tanggal_lokal": "2026-03-19",
                "lat": -3.3194,
                "lon": 114.5908,
                "mode_tinggi": "asal",
            },
        )
    assert not isinstance(exc_info.value, UnexpectedToolError)
