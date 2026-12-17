"""Tratamento dos sinais: médias/eficazes, cordões e histogramas (conforme manual SAP V4)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import FS


# --------------------------------------------------------------------------- médias
@dataclass
class WeldInfo:
    wire_diameter_mm: float = 1.2
    wire_density_gm: float = 8.88   # g/m (manual: "Densidade do Arame (g/m)")
    wire_price_kg: float = 0.0      # R$/kg
    gas_price_m3: float = 0.0       # R$/m3


def window_stats(sig: dict[str, np.ndarray], src: int, dt: float = 1.0,
                 i_arc_min: float = 20.0, info: WeldInfo | None = None) -> dict[str, np.ndarray]:
    """Amostras médias/eficazes de duração dt (1 s ou 0,1 s) para a fonte `src` (1 ou 2)."""
    info = info or WeldInfo()
    u, i = sig[f"U{src}"].astype(np.float64), sig[f"I{src}"].astype(np.float64)
    va, vz = sig[f"Va{src}"].astype(np.float64), sig[f"Vz{src}"].astype(np.float64)
    k = max(1, int(round(dt * FS)))
    n = len(u) // k
    if n == 0:
        return {}

    def r(x):
        return x[: n * k].reshape(n, k)

    U, I, VA, VZ = r(u), r(i), r(va), r(vz)
    arc = np.abs(I) >= i_arc_min
    tsa = arc.sum(1) / FS
    va_m = VA.mean(1)
    qm = (VA * arc).sum(1) / FS / 60.0                     # m de arame na amostra
    tc = va_m * 60.0 * info.wire_density_gm / 1000.0       # kg/h
    out = {
        "t": np.arange(n) * dt,
        "Um": U.mean(1), "Im": I.mean(1),
        "Ue": np.sqrt((U ** 2).mean(1)), "Ie": np.sqrt((I ** 2).mean(1)),
        "Va": va_m, "Vz": VZ.mean(1), "tsa": tsa,
        "P": (U * I).mean(1) / 1000.0,                     # kW
        "Qm": qm, "TC": tc,
        "QmA": np.cumsum(qm), "QzA": np.cumsum(VZ.sum(1) / FS / 60.0),
    }
    out["TA"] = out["QmA"] * info.wire_density_gm / 1000.0 * info.wire_price_kg
    out["TG"] = out["QzA"] / 1000.0 * info.gas_price_m3
    return out


def beads(stats: dict[str, np.ndarray], i_min: float = 20.0) -> list[dict]:
    """Cordões: início quando surge corrente, fim após uma amostra sem corrente."""
    if not stats:
        return []
    on = np.abs(stats["Im"]) >= i_min
    res, start = [], None
    for k, v in enumerate(np.append(on, False)):
        if v and start is None:
            start = k
        elif not v and start is not None:
            sl = slice(start, k)
            w = np.maximum(stats["tsa"][sl], 1e-9)
            res.append({
                "n": len(res) + 1, "t0": float(stats["t"][start]), "amostras": k - start,
                "Im": float(np.average(stats["Im"][sl], weights=w)),
                "Um": float(np.average(stats["Um"][sl], weights=w)),
                "Ie": float(np.sqrt(np.average(stats["Ie"][sl] ** 2, weights=w))),
                "Ue": float(np.sqrt(np.average(stats["Ue"][sl] ** 2, weights=w))),
                "P": float(np.average(stats["P"][sl], weights=w)),
                "tsa": float(stats["tsa"][sl].sum()),
                "Qm": float(stats["Qm"][sl].sum()),
                "E_kJ": float((stats["P"][sl] * (stats["t"][1] - stats["t"][0] if len(stats["t"]) > 1 else 1)).sum()),
            })
            start = None
    return res


# --------------------------------------------------------------------------- histogramas
HOLD = 5  # amostras (1 ms): um trecho só termina após mais de 5 amostras do outro lado (SAP V4, 0x433B48)


def _runs(mask: np.ndarray, hold: int = HOLD) -> tuple[np.ndarray, np.ndarray]:
    """Índices de início e fim (exclusivo) dos trechos True; lacunas de até `hold` amostras são ignoradas."""
    d = np.diff(np.concatenate(([0], mask.view(np.int8), [0])))
    b, e = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    if hold and len(b) > 1:
        keep = (b[1:] - e[:-1]) > hold          # lacuna longa separa trechos
        b = np.concatenate((b[:1], b[1:][keep]))
        e = np.concatenate((e[:-1][keep], e[-1:]))
    return b, e


@dataclass
class HistStats:
    name: str
    unit: str
    values: np.ndarray
    bin_width: float

    @property
    def total(self) -> int:
        return int(len(self.values))

    @property
    def mean(self) -> float:
        return float(self.values.mean()) if self.total else float("nan")

    @property
    def std(self) -> float:
        return float(self.values.std(ddof=1)) if self.total > 1 else float("nan")

    @property
    def rel(self) -> float:
        return 100.0 * self.std / self.mean if self.total > 1 and self.mean else float("nan")

    def bins(self):
        if not self.total:
            return np.array([0.0, self.bin_width]), np.array([0])
        lo = np.floor(self.values.min() / self.bin_width) * self.bin_width
        hi = np.ceil(self.values.max() / self.bin_width + 1e-9) * self.bin_width + self.bin_width
        edges = np.arange(lo, hi + self.bin_width / 2, self.bin_width)
        cnt, _ = np.histogram(self.values, edges)
        return edges, cnt


def transfer_histograms(u: np.ndarray, i: np.ndarray, u_thr: float | None = None,
                        i_thr: float | None = None, wire_d_mm: float = 1.2,
                        va_m_min: float = 0.0) -> dict:
    """Histogramas da transferência metálica (manual SAP V4, item 2.2).

    Limiares padrão como no SAP V4 (rotina 0x433B48): corrente = média de |I|;
    tensão baixa (arco × curto) = média de |U| − 5 V; tensão alta (picos Up) = média de |U| + 3 V.
    Um limiar informado pelo usuário substitui os padrões (o de tensão vale para ambos).
    Cada trecho só termina após mais de 1 ms (5 amostras) do outro lado do limiar.
    - Período T entre inícios de curtos consecutivos; Ta = tempo de arco, Tc = tempo de curto.
    - Ip / Up: pico de cada trecho acima do limiar; Ds/Dd: maiores taxas de subida/descida (A/ms).
    """
    u = np.asarray(u, np.float64)
    i = np.asarray(i, np.float64)
    um = float(np.mean(np.abs(u)))
    u_low = um - 5.0 if u_thr is None else u_thr
    u_high = um + 3.0 if u_thr is None else u_thr
    u_thr = u_low
    i_thr = float(np.mean(np.abs(i))) if i_thr is None else i_thr
    ms = 1000.0 / FS

    s0, s1 = _runs(u < u_low)           # curtos (com retenção de 1 ms)
    a0, a1 = s1[:-1], s0[1:]            # arcos = intervalos entre curtos
    T = np.diff(s0) * ms
    Tc = (s1 - s0) * ms
    Ta = (a1 - a0) * ms
    # descarta trechos cortados nas bordas
    if len(s0) and s0[0] == 0:
        Tc = Tc[1:]
    if len(s1) and s1[-1] == len(u):
        Tc = Tc[:-1]
    h0, h1 = _runs(u >= u_high)
    Up = np.array([u[b:e].max() for b, e in zip(h0, h1)]) if len(h0) else np.array([])

    p0, p1 = _runs(i >= i_thr)
    Ip = np.array([i[b:e].max() for b, e in zip(p0, p1)]) if len(p0) else np.array([])
    di = np.diff(i) / ms                # A/ms
    Ds, Dd = [], []
    for b, e in zip(p0, p1):
        lo, hi = max(b - 1, 0), min(e, len(di))
        seg = di[lo:hi]
        if len(seg):
            Ds.append(seg.max())
            Dd.append(-seg.min())
    out = {
        "T": HistStats("Período de transferência", "ms", T, 1.0),
        "Ta": HistStats("Período de arco", "ms", Ta, 1.0),
        "Tc": HistStats("Período de curto-circuito", "ms", Tc, 0.2),
        "Ip": HistStats("Picos de corrente", "A", Ip, 5.0),
        "Up": HistStats("Picos de tensão", "V", Up, 1.0),
        "Ds": HistStats("Derivada de subida da corrente", "A/ms", np.array(Ds), 5.0),
        "Dd": HistStats("Derivada de descida da corrente", "A/ms", np.array(Dd), 5.0),
    }
    general = {
        "Um": float(u.mean()), "Ue": float(np.sqrt((u ** 2).mean())),
        "Im": float(i.mean()), "Ie": float(np.sqrt((i ** 2).mean())),
        "P": float((u * i).mean()), "u_thr": u_thr, "u_high": u_high, "i_thr": i_thr,
    }
    if out["T"].total and va_m_min > 0:
        area = np.pi * wire_d_mm ** 2 / 4.0                    # mm²
        vm = area * (va_m_min * 1000.0 / 60.0) * out["T"].mean / 1000.0  # mm³ por gota
        general["Vm"] = vm
        general["Dm"] = (6.0 * vm / np.pi) ** (1 / 3)
    out["_geral"] = general
    return out
