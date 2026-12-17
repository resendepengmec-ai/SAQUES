"""Arquivos compatíveis com o SAP V4: .aqi (instantâneos) e exportação em texto.

.aqi (validado com 10 ensaios; rotina de gravação 0x43F2A4 do SAPV4.41Ds.exe):
  +0 int32 indicador (1 = tabela de 10 linhas, versão atual; 0 = legado 8 linhas)
  +4 int32 N amostras;  +8 bloco "Informações" (2428 bytes)
  +2436 float32 PLANAR: 8 blocos de N valores — U1, I1, Vz1, Va1, U2, I2, Vz2, Va2; fs = 5000 Hz.
.aqm (médias): +8 N, +12 amostras/s (1 ou 10), +22 bloco "Informações", +2450 vetores float32.
Bloco "Informações": +0/+4 int32 comprimento das observações (fonte 1/2), +8/+418 textos
(410 bytes, caractere i no byte i), +828/+1628 colunas Fonte 1/2: 20 linhas × 40 bytes.
"""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

from . import FS
from .protocol import CHANNELS

AQI_HEADER = 2436
AQI_ORDER = ("U1", "I1", "Vz1", "Va1", "U2", "I2", "Vz2", "Va2")      # ordem no arquivo
EXPORT_ORDER = ("U1", "I1", "Va1", "Vz1", "U2", "I2", "Va2", "Vz2")   # ordem do TXT (manual 6.8)
INFO_SIZE = 2428
ENC = "cp1252"
INFO_ROWS = ["cabecalho", "Processo", "Vel. arame de ref. (m/min)", "Material do arame",
             "Diâmetro do arame (mm)", "Densidade do arame (g/m)", "Preço do arame (R$/kg)",
             "Tipo de gás", "Vazão de ref. (l/min)", "Preço do gás (R$/m³)"]
INFO_ROWS_LEGACY = INFO_ROWS[:6] + INFO_ROWS[7:9]


def _cstr(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode(ENC, "replace")


def parse_info(blk: bytes, flag: int) -> dict:
    """Bloco 'Informações' → {'obs': (t1, t2), 'fonte1': {linha: valor}, 'fonte2': {...}}."""
    n1, n2 = struct.unpack_from("<ii", blk, 0)

    def memo(off, n):
        n = max(0, min(n, 400))
        return blk[off + 1: off + n].decode(ENC, "replace") if n > 1 else ""
    rows = INFO_ROWS if flag == 1 else INFO_ROWS_LEGACY
    out = {"obs": (memo(8, n1), memo(418, n2))}
    for k, base in ((1, 828), (2, 1628)):
        out[f"fonte{k}"] = {name: _cstr(blk[base + 40 * r: base + 40 * r + 40]) for r, name in enumerate(rows)}
    return out


def build_info(info: dict) -> bytes:
    """Inverso de parse_info, sempre no formato atual (10 linhas)."""
    blk = bytearray(INFO_SIZE)
    for k, (off_len, off_buf) in enumerate(((0, 8), (4, 418))):
        t = info.get("obs", ("", ""))[k].encode(ENC, "replace")[:399]
        struct.pack_into("<i", blk, off_len, len(t) + 1 if t else 0)
        blk[off_buf + 1: off_buf + 1 + len(t)] = t
    for k, base in ((1, 828), (2, 1628)):
        col = info.get(f"fonte{k}", {})
        for r, name in enumerate(INFO_ROWS):
            b = str(col.get(name, "")).encode(ENC, "replace")[:39]
            blk[base + 40 * r: base + 40 * r + len(b)] = b
    return bytes(blk)


def header_info(header: bytes) -> dict:
    flag = struct.unpack_from("<i", header, 0)[0]
    return parse_info(header[8:8 + INFO_SIZE], flag)


def make_header(info: dict) -> bytes:
    return struct.pack("<ii", 1, 0) + build_info(info)


def _blank_header() -> bytearray:
    return bytearray(make_header({}))


def read_aqi(path: str | Path) -> tuple[dict[str, np.ndarray], bytes]:
    b = Path(path).read_bytes()
    if len(b) < AQI_HEADER:
        raise ValueError("arquivo .aqi muito curto")
    n = struct.unpack_from("<I", b, 4)[0]
    need = AQI_HEADER + n * 4 * len(AQI_ORDER)
    if n == 0 or len(b) < need:
        raise ValueError(f"cabeçalho indica {n} amostras, mas o arquivo tem {len(b)} bytes")
    data = np.frombuffer(b, "<f4", count=n * 8, offset=AQI_HEADER).reshape(8, n)
    sig = {ch: data[k].astype(np.float32) for k, ch in enumerate(AQI_ORDER)}
    return sig, b[:AQI_HEADER]


def write_aqi(path: str | Path, sig: dict[str, np.ndarray], header: bytes | None = None):
    n = len(sig["U1"])
    h = bytearray(header) if header else _blank_header()
    struct.pack_into("<I", h, 4, n)
    body = np.vstack([np.asarray(sig[c], "<f4") for c in AQI_ORDER]).tobytes()
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(bytes(h) + body)
    tmp.replace(path)  # gravação atômica


AQM_HEADER = 22 + INFO_SIZE
_AQM_SRC = ["U", "I", "P", "Qm", "tsa", "Vz", "Va", "QmA"]


def read_aqm(path: str | Path) -> tuple[dict[int, dict[str, np.ndarray]], float, dict]:
    """Lê médias (.aqm). Retorna ({1: série, 2: série}, dt, informações).
    21 vetores = versão atual; 19 = legado (eficazes ausentes — hipótese, ver relatório)."""
    b = Path(path).read_bytes()
    flag, _, n, per_s = struct.unpack_from("<iiii", b, 0)
    body = len(b) - AQM_HEADER
    if n <= 0 or body <= 0 or body % (4 * n):
        raise ValueError(f"arquivo .aqm inconsistente (N={n}, corpo={body} bytes)")
    k = body // (4 * n)
    v = np.frombuffer(b, "<f4", k * n, AQM_HEADER).reshape(k, n).astype(np.float64)
    if k == 21:
        f1, f2, ef = v[1:9], v[9:17], v[17:21]
    elif k == 19:
        f1, f2, ef = v[1:9], v[11:19], None
    else:
        raise ValueError(f".aqm com {k} vetores não suportado")
    res = {}
    for src, blk in ((1, f1), (2, f2)):
        d = dict(zip(_AQM_SRC, blk))
        m = {"Um": d["U"], "Im": d["I"], "P": d["P"], "Qm": d["Qm"], "tsa": d["tsa"], "Vz": d["Vz"], "Va": d["Va"]}
        if ef is not None:
            m["Ue"], m["Ie"] = ef[2 * (src - 1)], ef[2 * (src - 1) + 1]
        else:
            m["Ue"], m["Ie"] = np.abs(m["Um"]), np.abs(m["Im"])
        res[src] = m
    return res, 1.0 / (per_s or 1), parse_info(b[22:AQM_HEADER], flag)


def write_aqm(path: str | Path, means: dict[int, dict[str, np.ndarray]], dt: float, info: dict):
    """Grava médias no formato atual (21 vetores), lido pelo SAP V4.41."""
    n = len(means[1]["Um"])
    vecs = [np.zeros(n)]
    for src in (1, 2):
        m = means[src]
        qm = np.asarray(m["Qm"])
        vecs += [m["Um"], m["Im"], m["P"], qm, m["tsa"], m["Vz"], m["Va"], np.cumsum(qm)]
    vecs += [means[1]["Ue"], means[1]["Ie"], means[2]["Ue"], means[2]["Ie"]]
    head = struct.pack("<iiii", 1, 0, n, int(round(1 / dt))) + struct.pack("<hhh", 0, 0, 0) + build_info(info)
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(head + np.vstack([np.asarray(x, "<f4") for x in vecs]).tobytes())
    tmp.replace(path)


def export_inst_txt(path: str | Path, sig: dict[str, np.ndarray], t0: float = 0.0):
    """Exportação no formato do manual (item 6.8): tempo + 8 colunas, notação 0,0000E+00."""
    n = len(sig["U1"])
    t = t0 + np.arange(n) / FS
    cols = [t] + [np.asarray(sig[c], np.float64) for c in EXPORT_ORDER]
    m = np.column_stack(cols)
    lines = ["\t".join(f"{v:.4E}".replace(".", ",") for v in row) for row in m]
    Path(path).write_text("\n".join(lines) + "\n", encoding="latin-1")


def export_csv(path: str | Path, table: dict[str, np.ndarray], columns: list[str]):
    m = np.column_stack([np.asarray(table[c], np.float64) for c in columns])
    head = ";".join(columns)
    body = "\n".join(";".join(f"{v:.6g}".replace(".", ",") for v in row) for row in m)
    Path(path).write_text(head + "\n" + body + "\n", encoding="utf-8-sig")
