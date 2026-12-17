"""Decodificação do fluxo do hardware SAP V4.

O SAP V4 é visto pelo Windows como um dispositivo de áudio USB ("IMC ENG. SAPV4.").
O software original abre a entrada com waveIn (PCM 16 bits, mono) e interpreta o
fluxo como quadros de 8 palavras int16 (rotina 0x4156D8 do SAPV4.41Ds.exe):

  w0  U1   int16   U1  = w0*AngularU1 + LinearU1
  w1  I1   int16   I1  = w1*AngularI1 + LinearI1
  w2  Vz1  int16   vazão de gás 1 (linear ou polinômio de 4ª ordem)
  w3  Va   uint16  byte baixo = vel. arame 1, byte alto = vel. arame 2
  w4  U2   int16
  w5  I2   int16
  w6  Vz2  int16
  w7  stat uint16  bits 6..13 = tensão da bateria (8 bits);
                   bit 14 e bit 15 = trens de pulsos (contados por alternância)

Valores abaixo dos mínimos do .CNF são zerados (|U|<Umin, |I|<Imin, Va<Vamin, Vz<Vzmin).
"""
from __future__ import annotations

import numpy as np

from . import WORDS_PER_FRAME
from .calibration import Calibration

CHANNELS = ("U1", "I1", "Va1", "Vz1", "U2", "I2", "Va2", "Vz2")
UNITS = {"U": "V", "I": "A", "Va": "m/min", "Vz": "l/min"}


def unit(ch: str) -> str:
    return UNITS[ch.rstrip("12")]


def _flow(raw: np.ndarray, cal: Calibration, n: int) -> np.ndarray:
    a, b = cal[f"AngularVz{n}"], cal[f"LinearVz{n}"]
    if not cal.poly_flow:
        return raw * a + b
    a2, a3, a4 = cal[f"A2Vz{n}"], cal[f"A3Vz{n}"], cal[f"A4Vz{n}"]
    return (((a4 * raw + a3) * raw + a2) * raw + a) * raw + b


def decode(words: np.ndarray, cal: Calibration) -> dict[str, np.ndarray]:
    """Converte palavras int16 (já alinhadas ao início de quadro) em grandezas físicas."""
    n = len(words) // WORDS_PER_FRAME
    f = np.asarray(words[: n * WORDS_PER_FRAME], dtype=np.int16).reshape(n, WORDS_PER_FRAME)
    s = f.astype(np.float32)
    u = f.view(np.uint16)
    out = {
        "U1": s[:, 0] * cal["AngularU1"] + cal["LinearU1"],
        "I1": s[:, 1] * cal["AngularI1"] + cal["LinearI1"],
        "Vz1": _flow(s[:, 2], cal, 1),
        "Va1": (u[:, 3] & 0xFF).astype(np.float32) * cal["AngularVa1"] + cal["LinearVa1"],
        "U2": s[:, 4] * cal["AngularU2"] + cal["LinearU2"],
        "I2": s[:, 5] * cal["AngularI2"] + cal["LinearI2"],
        "Vz2": _flow(s[:, 6], cal, 2),
        "Va2": (u[:, 3] >> 8).astype(np.float32) * cal["AngularVa2"] + cal["LinearVa2"],
    }
    for ch in ("U1", "I1", "U2", "I2"):
        v = out[ch]
        v[np.abs(v) < cal[f"{ch}min"]] = 0.0
    for ch in ("Va1", "Vz1", "Va2", "Vz2"):
        v = out[ch]
        v[v < cal[f"{ch}min"]] = 0.0
    out = {k: out[k].astype(np.float32) for k in CHANNELS}
    status = u[:, 7]
    out["_ubat_raw"] = ((status & 0x3FFF) >> 6).astype(np.float32)
    out["_p1"] = ((status >> 14) & 1).astype(np.uint8)
    out["_p2"] = ((status >> 15) & 1).astype(np.uint8)
    return out


def battery_voltage(ubat_raw: np.ndarray, cal: Calibration) -> float:
    if len(ubat_raw) == 0:
        return float("nan")
    return float(np.median(ubat_raw) * cal["AngularUbat"] + cal["LinearUbat"])


def encode(data: dict[str, np.ndarray], cal: Calibration, ubat: float = 12.6) -> np.ndarray:
    """Inverso de decode() — usado pelo simulador e pelos testes."""
    n = len(data["U1"])
    w = np.zeros((n, WORDS_PER_FRAME), dtype=np.int32)

    def lin(x, ch):
        return np.rint((np.asarray(x, np.float64) - cal[f"Linear{ch}"]) / cal[f"Angular{ch}"])

    w[:, 0] = lin(data["U1"], "U1")
    w[:, 1] = lin(data["I1"], "I1")
    w[:, 2] = lin(data["Vz1"], "Vz1")
    w[:, 4] = lin(data["U2"], "U2")
    w[:, 5] = lin(data["I2"], "I2")
    w[:, 6] = lin(data["Vz2"], "Vz2")
    va1 = np.clip(lin(data["Va1"], "Va1"), 0, 255).astype(np.int32)
    va2 = np.clip(lin(data["Va2"], "Va2"), 0, 255).astype(np.int32)
    w[:, 3] = va1 | (va2 << 8)
    braw = int(np.clip(round((ubat - cal["LinearUbat"]) / cal["AngularUbat"]), 0, 255))
    w[:, 7] = braw << 6
    w[:, [0, 1, 2, 4, 5, 6]] = np.clip(w[:, [0, 1, 2, 4, 5, 6]], -32768, 32767)
    return w.astype(np.uint16).view(np.int16).reshape(-1)


def find_alignment(words: np.ndarray, cal: Calibration | None = None) -> tuple[int, float]:
    """Estima o deslocamento (0..7) do início de quadro num bloco de palavras.

    Critérios para a coluna candidata a status (w7): os 6 bits baixos não são
    usados pelo software original; o campo de bateria quase não varia; e a
    tensão de bateria resultante é plausível (9–15 V). O último critério evita
    confundir w7 com canais ociosos (arame/gás em zero antes de soldar).
    Retorna (deslocamento, confiança 0..1).

    ATENÇÃO: heurística ainda não validada com o hardware real — ver relatório.
    """
    cal = cal or Calibration()
    w = np.asarray(words, dtype=np.int16).view(np.uint16)
    n = (len(w) - WORDS_PER_FRAME) // WORDS_PER_FRAME
    if n < 16:
        return 0, 0.0
    scores = []
    for off in range(WORDS_PER_FRAME):
        col = w[off + 7: off + 7 + n * WORDS_PER_FRAME: WORDS_PER_FRAME]
        low = np.mean((col & 0x3F) != 0)
        bat = ((col & 0x3FFF) >> 6).astype(np.int32)
        med = int(np.median(bat))
        spread = np.mean(np.abs(bat - med) > 2)
        volts = med * cal["AngularUbat"] + cal["LinearUbat"]
        implausible = 0.0 if 9.0 <= volts <= 15.0 else 1.0
        scores.append(low + spread + implausible)
    scores = np.array(scores)
    best = int(np.argmin(scores))
    others = np.delete(scores, best)
    conf = float(np.clip((others.min() - scores[best]) / 1.0, 0.0, 1.0))
    return best, conf
