"""Caracterização automática do modo de transferência metálica (MIG/MAG), por janela e por fonte.

Classificador determinístico e explicável, sem aprendizado de máquina. Cada janela recebe um modo,
a frase com os números que decidiram (``motivo``) e as medidas. Quando o sinal elétrico não basta,
o resultado é ``indeterminado`` ou ``sem_curto``: um rótulo errado é pior que a abstenção.

Limites (declarados também na interface):
- Em ``pulsado`` e ``ca`` o rótulo descreve a forma de onda imposta pela fonte, não "uma gota por pulso".
- O sinal elétrico não mede diâmetro de gota nem distingue submodos; confirmação exige filmagem rápida.
- Só vale para MIG/MAG (plasma, TIG etc. não têm transferência de metal: use "não classificar").
- Não há ensaio real de globular, goticular nem misto entre os exemplos: esses modos só foram
  testados com sinais sintéticos.

Convenções numéricas (a versão web reproduz exatamente):
- percentis com interpolação linear (padrão do ``np.percentile``);
- ``dp_i`` com desvio padrão populacional (ddof = 0) sobre as amostras;
- CV de Tc e Ta com ddof = 1 (amostra de eventos), como os histogramas do SAP V4.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import FS

MODOS = ("sem_arco", "ca", "pulsado", "curto_circuito", "misto", "sem_curto",
         "globular", "goticular", "indeterminado")
NOMES = {"sem_arco": "Sem arco", "ca": "Corrente alternada", "pulsado": "Pulsado",
         "curto_circuito": "Curto-circuito", "misto": "Misto", "sem_curto": "Sem curto-circuito",
         "globular": "Globular", "goticular": "Goticular", "indeterminado": "Indeterminado"}
SEM_PREDOMINANCIA = "sem_predominancia"


@dataclass(frozen=True)
class Parametros:
    """Limiares do classificador. Origem:
    - ``fcc_min`` (3 %) e a lógica do limiar X (DP da corrente): Resende (2007), UFMG.
    - ``x_dp``: depende de arame, gás e fonte (4 %, 10 % e 15 % em três arames inoxidáveis em
      Resende, 2007). SEM valor padrão: o usuário informa; ``None`` = não calibrado.
    - Todos os demais: escolha de protótipo, ajustada nos 11 ensaios de exemplo do SAP V4
      (portanto sem prova de generalização).
    """
    fs: float = FS
    janela_s: float = 1.0          # protótipo: janela de classificação
    n_min: int = 1000              # protótipo: menos amostras que isso (0,2 s) = janela curta
    u_curto: float = 10.0          # protótipo: |u| abaixo disso é curto…
    curto_min_amostras: int = 2    # protótipo: …por pelo menos 2 amostras seguidas (0,4 ms)
    u_arco_min: float = 5.0        # protótipo: média de |u| abaixo disso = sem arco
    i_arco_min: float = 20.0       # protótipo: média de |i| abaixo disso = sem arco
    i_polaridade: float = 20.0     # protótipo: |i| acima disso define o sinal da corrente
    frac_ca: float = 0.05          # protótipo: as duas polaridades em mais de 5 % das amostras = CA
    razao_pulso: float = 2.0       # protótipo: P95/P10 de |i| a partir do qual há pulsos
    f_pulso_min: float = 20.0      # protótipo: subidas de corrente por segundo
    hist_baixa: float = 0.35       # protótipo: histerese das subidas, fração de (P95 − P10)
    hist_alta: float = 0.65
    reg_pulso_max: float = 10.0    # protótipo: mediana da variação local do período (%)
    reg_min_periodos: int = 6      # protótipo: "mais de 5 períodos"
    assoc_antes_s: float = 0.003   # protótipo: curto até 3 ms antes…
    assoc_depois_s: float = 0.001  # …ou 1 ms depois da subida da corrente
    assoc_curto: float = 0.5       # protótipo: fração de subidas ligadas a curto
    fcc_min: float = 3.0           # Resende (2007): fator de curto-circuito (%)
    f_curto_misto: float = 1.0     # protótipo: curtos por segundo para "misto"
    ivcc_min_curtos: int = 10      # protótipo: IVcc só com pelo menos 10 curtos
    predominancia: float = 70.0    # protótipo: % das janelas com arco para haver modo predominante
    x_dp: float | None = None      # Resende (2007): limiar X do DP da corrente (%), sem padrão


@dataclass
class Resultado:
    modo: str
    motivo: str
    medidas: dict[str, float] = field(default_factory=dict)
    t0: float = 0.0
    t1: float = 0.0


def _br(x: float, casas: int = 1) -> str:
    return "—" if not math.isfinite(x) else f"{x:.{casas}f}".replace(".", ",")


def _trechos(mask: np.ndarray, minimo: int) -> tuple[np.ndarray, np.ndarray]:
    """Início e fim (exclusivo) dos trechos True com pelo menos ``minimo`` amostras (sem retenção)."""
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    b, e = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    ok = (e - b) >= minimo
    return b[ok], e[ok]


def _subidas(a: np.ndarray, baixo: float, alto: float) -> np.ndarray:
    """Índices em que |i| sobe acima de ``alto`` vindo de abaixo de ``baixo`` (histerese).
    Antes do primeiro evento o estado é "baixo"; começar já acima de ``alto`` não conta como subida."""
    ev = np.where(a >= alto, 1, np.where(a <= baixo, -1, 0)).astype(np.int8)
    idx = np.where(ev != 0, np.arange(len(a)), -1)
    np.maximum.accumulate(idx, out=idx)
    est = np.where(idx >= 0, ev[np.maximum(idx, 0)], -1)
    ant = np.concatenate((est[:1], est[:-1]))
    return np.flatnonzero((est == 1) & (ant == -1))


def _cv(x: np.ndarray) -> float:
    if len(x) < 2:
        return math.nan
    m = float(x.mean())
    return float(x.std(ddof=1)) / m if m > 0 else math.nan


def medidas(u: np.ndarray, i: np.ndarray, p: Parametros = Parametros()) -> dict[str, float]:
    """Medidas de uma janela (todas float; NaN quando indefinidas)."""
    u = np.asarray(u, np.float64)
    i = np.asarray(i, np.float64)
    n = len(u)
    dur = n / p.fs
    au, ai = np.abs(u), np.abs(i)
    m_u, m_i = float(au.mean()), float(ai.mean())
    b, e = _trechos(au < p.u_curto, p.curto_min_amostras)
    em_curto = int((e - b).sum())
    p10, p95 = (float(x) for x in np.percentile(ai, [10, 95]))
    sub = _subidas(ai, p10 + p.hist_baixa * (p95 - p10), p10 + p.hist_alta * (p95 - p10))
    per = np.diff(sub).astype(np.float64)
    reg = (100.0 * float(np.median(np.abs(np.diff(per)) / per[:-1]))
           if len(per) >= p.reg_min_periodos else math.nan)
    if len(sub):
        curto = np.zeros(n + 1, np.int64)                 # soma acumulada das amostras em curto
        np.add.at(curto, b, 1)
        np.add.at(curto, e, -1)
        mask = np.cumsum(curto[:-1]) > 0
        acc = np.concatenate(([0], np.cumsum(mask)))
        lo = np.clip(sub - int(round(p.assoc_antes_s * p.fs)), 0, n)
        hi = np.clip(sub + int(round(p.assoc_depois_s * p.fs)) + 1, 0, n)
        assoc = float(np.mean(acc[hi] - acc[lo] > 0))
    else:
        assoc = math.nan
    tc = (e - b) / p.fs * 1000.0
    ta = (b[1:] - e[:-1]) / p.fs * 1000.0
    return {
        "n": float(n), "u_med": m_u, "i_med": m_i,
        "fcc": 100.0 * em_curto / n, "f_curto": len(b) / dur,
        "dp_i": 100.0 * float(ai.std()) / m_i if m_i > 0 else math.nan,
        "frac_neg": float(np.mean(i < -p.i_polaridade)), "frac_pos": float(np.mean(i > p.i_polaridade)),
        "razao_i": p95 / max(p10, 1.0), "f_pulso": len(sub) / dur, "reg_pulso": reg, "assoc": assoc,
        "n_curtos": float(len(b)), "cv_tc": _cv(tc), "cv_ta": _cv(ta), "ivcc": math.nan,
    }


def classificar(u, i, params: Parametros = Parametros()) -> Resultado:
    """Classifica uma janela. A primeira regra que valer decide; medida NaN não satisfaz nenhuma."""
    p = params
    u = np.asarray(u, np.float64)
    i = np.asarray(i, np.float64)
    if len(u) != len(i):
        raise ValueError("u e i com tamanhos diferentes")
    if len(u) < p.n_min:
        return Resultado("indeterminado", f"Indeterminado: janela curta ({len(u)} amostras, mínimo {p.n_min})",
                         {"n": float(len(u))})
    if not (np.isfinite(u).all() and np.isfinite(i).all()):
        return Resultado("indeterminado", "Indeterminado: a janela tem valores inválidos (NaN ou infinito)",
                         {"n": float(len(u))})
    m = medidas(u, i, p)
    pct = lambda x: _br(100 * x, 0)
    if m["u_med"] < p.u_arco_min or m["i_med"] < p.i_arco_min:
        return Resultado("sem_arco", f"Sem arco: média de |U| {_br(m['u_med'])} V, média de |I| {_br(m['i_med'])} A "
                         f"(mínimos {_br(p.u_arco_min, 0)} V e {_br(p.i_arco_min, 0)} A)", m)
    if min(m["frac_neg"], m["frac_pos"]) > p.frac_ca:
        return Resultado("ca", f"Corrente alternada: {pct(m['frac_neg'])}% das amostras abaixo de −{_br(p.i_polaridade, 0)} A "
                         f"e {pct(m['frac_pos'])}% acima de +{_br(p.i_polaridade, 0)} A (> {pct(p.frac_ca)}%)", m)
    if (m["razao_i"] >= p.razao_pulso and m["f_pulso"] >= p.f_pulso_min and m["assoc"] < p.assoc_curto
            and m["reg_pulso"] < p.reg_pulso_max):
        return Resultado("pulsado", f"Pulsado: P95/P10 da corrente {_br(m['razao_i'], 2)} (≥ {_br(p.razao_pulso, 0)}), "
                         f"{_br(m['f_pulso'])} pulsos/s, variação local do período {_br(m['reg_pulso'])}% "
                         f"(< {_br(p.reg_pulso_max, 0)}%), {pct(m['assoc'])}% dos pulsos ligados a curto", m)
    if m["fcc"] > p.fcc_min and m["assoc"] >= p.assoc_curto:
        if m["n_curtos"] >= p.ivcc_min_curtos:
            m["ivcc"] = m["cv_tc"] + m["cv_ta"]
        return Resultado("curto_circuito", f"Curto-circuito: Fcc {_br(m['fcc'])}% (> {_br(p.fcc_min, 0)}%), "
                         f"{_br(m['f_curto'], 0)} curtos/s, {pct(m['assoc'])}% dos picos ligados a curto", m)
    if m["f_curto"] >= p.f_curto_misto:
        return Resultado("misto", f"Misto: {_br(m['f_curto'])} curtos/s (≥ {_br(p.f_curto_misto, 0)}), mas Fcc "
                         f"{_br(m['fcc'])}% ou {pct(m['assoc']) if math.isfinite(m['assoc']) else '—'}% de picos ligados "
                         "a curto não confirmam curto-circuito", m)
    if m["razao_i"] >= p.razao_pulso:
        return Resultado("indeterminado", f"Indeterminado: corrente variável (P95/P10 {_br(m['razao_i'], 2)}) sem curtos "
                         "nem pulsos regulares", m)
    if p.x_dp is None or not math.isfinite(p.x_dp):
        return Resultado("sem_curto", f"Sem curto-circuito: Fcc {_br(m['fcc'])}%, DP da corrente {_br(m['dp_i'])}%. "
                         "Globular ou goticular: exige calibração do limiar X", m)
    if m["dp_i"] > p.x_dp:
        return Resultado("globular", f"Globular: sem curtos, DP da corrente {_br(m['dp_i'])}% (> X = {_br(p.x_dp)}%)", m)
    if m["dp_i"] <= p.x_dp:
        return Resultado("goticular", f"Goticular: sem curtos, DP da corrente {_br(m['dp_i'])}% (≤ X = {_br(p.x_dp)}%)", m)
    return Resultado("indeterminado", "Indeterminado: DP da corrente indefinido", m)


def classificar_ensaio(u, i, params: Parametros = Parametros(), t0: float = 0.0) -> dict:
    """Janelas consecutivas de ``params.janela_s``; a última, se incompleta, é descartada.

    Devolve ``janelas`` (lista de Resultado com t0/t1), ``percentual`` (% de cada modo entre as janelas
    com arco), ``com_arco`` (nº de janelas com arco) e ``predominante`` (modo com mais de
    ``params.predominancia`` % das janelas com arco; ``sem_predominancia`` se nenhum; ``sem_arco`` se não há arco).
    """
    u = np.asarray(u, np.float64)
    i = np.asarray(i, np.float64)
    nj = int(round(params.janela_s * params.fs))
    janelas = []
    for k in range(len(u) // nj if nj > 0 else 0):
        r = classificar(u[k * nj:(k + 1) * nj], i[k * nj:(k + 1) * nj], params)
        r.t0 = t0 + k * nj / params.fs
        r.t1 = r.t0 + nj / params.fs
        janelas.append(r)
    arco = [r.modo for r in janelas if r.modo != "sem_arco"]
    pct = {md: 100.0 * arco.count(md) / len(arco) for md in MODOS if md != "sem_arco"} if arco else {}
    if not janelas:
        pred = "indeterminado"
    elif not arco:
        pred = "sem_arco"
    else:
        top = max(pct, key=pct.get)
        pred = top if pct[top] > params.predominancia else SEM_PREDOMINANCIA
    return {"janelas": janelas, "percentual": pct, "com_arco": len(arco), "predominante": pred}


def faixa_arco(i, params: Parametros = Parametros(), margem_s: float = 0.5) -> tuple[int, int]:
    """Trecho com arco: da primeira à última amostra com |i| ≥ ``i_arco_min``, sem ``margem_s`` em cada ponta.
    Devolve (início, fim exclusivo); (0, 0) se não houver arco."""
    a = np.flatnonzero(np.abs(np.asarray(i)) >= params.i_arco_min)
    if not len(a):
        return 0, 0
    m = int(round(margem_s * params.fs))
    b0, b1 = int(a[0]) + m, int(a[-1]) + 1 - m
    return (b0, b1) if b1 > b0 else (0, 0)


COLUNAS_CSV = [("fcc", "Fcc (%)"), ("f_curto", "Curtos por s"), ("dp_i", "DP da corrente (%)"),
               ("frac_neg", "Fracao I < -20 A"), ("frac_pos", "Fracao I > +20 A"), ("razao_i", "P95/P10 de |I|"),
               ("f_pulso", "Pulsos por s"), ("reg_pulso", "Variacao local do periodo (%)"),
               ("assoc", "Pulsos ligados a curto"), ("ivcc", "IVcc"), ("u_med", "Media de |U| (V)"),
               ("i_med", "Media de |I| (A)")]


def csv_janelas(janelas: list[Resultado], fonte: int | None = None) -> str:
    """CSV de uma linha por janela: separador ';', vírgula decimal, motivo entre aspas."""
    num = lambda x: "" if not math.isfinite(x) else f"{x:.6g}".replace(".", ",")
    cab = (["Fonte"] if fonte else []) + ["Inicio (s)", "Fim (s)", "Modo"] + [c for _, c in COLUNAS_CSV] + ["Motivo"]
    linhas = [";".join(cab)]
    for r in janelas:
        cel = ([str(fonte)] if fonte else []) + [num(r.t0), num(r.t1), r.modo]
        cel += [num(r.medidas.get(k, math.nan)) for k, _ in COLUNAS_CSV]
        cel.append('"' + r.motivo.replace('"', "'") + '"')
        linhas.append(";".join(cel))
    return "\r\n".join(linhas) + "\r\n"
