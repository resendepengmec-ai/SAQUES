"""Calibração dos sensores pelo valor bruto do hardware (só numpy).

Fluxo: o usuário aplica um valor de referência conhecido, o programa mede o bruto do canal nos
últimos segundos e o usuário confirma o ponto. Com pelo menos 3 pontos, o ajuste dá os
coeficientes do SAPV4.CNF (valor = bruto × Angular + Linear).

- Tensão (fonte CC), vazão de gás e velocidade do arame: média do bruto × referência,
  regressão linear por mínimos quadrados.
- Corrente (CA 60 Hz): RMS do bruto × RMS de referência (alicate true RMS). Ajuste
  RMS² = a·I² + b (b = ruído do sensor ao quadrado); Angular = sinal/√a, com o sinal (polaridade)
  do CNF atual, porque o RMS não tem sinal; Linear = −Angular × média do bruto (a média da corrente
  CA é zero).

A versão web (labforce-nupef/saques/js/calibrar.js) reproduz estas funções (testes/referencias.json).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from . import FS, WORDS_PER_FRAME

MIN_PONTOS = 3
# grandeza: (nome, unidade da referência, tipo de ponto, texto para o usuário)
GRANDEZAS = {
    "U": ("Tensão", "V", "cc", "Ligue uma fonte CC estável na entrada de tensão e meça o valor com um multímetro."),
    "I": ("Corrente", "A", "ca", "Passe uma corrente CA de 60 Hz pelo sensor e meça o valor eficaz com um alicate true RMS."),
    "Vz": ("Vazão de gás", "l/min", "cc", "Ajuste uma vazão estável e leia o valor num medidor de vazão de referência."),
    "Va": ("Velocidade do arame", "m/min", "cc", "Ajuste uma velocidade estável e meça o arame com um tacômetro ou comprimento por tempo."),
}
COLUNA = {"U1": 0, "I1": 1, "Vz1": 2, "Va1": 3, "U2": 4, "I2": 5, "Vz2": 6, "Va2": 3}
FREQ_CA = (55.0, 65.0)          # faixa aceita para a corrente "de 60 Hz"
R2_MIN = 0.999                  # abaixo disso o ajuste recebe aviso
RES_MAX = 0.02                  # resíduo máximo aceito sem aviso: 2 % do maior valor de referência


def grandeza(canal: str) -> str:
    return canal.rstrip("12")


def bruto(quadros: np.ndarray, canal: str) -> np.ndarray:
    """Valores brutos de um canal em quadros alinhados (n × 8, int16)."""
    q = np.asarray(quadros, np.int16).reshape(-1, WORDS_PER_FRAME)
    c = q[:, COLUNA[canal]]
    if canal == "Va1":
        return (c.view(np.uint16) & 0xFF).astype(np.float64)
    if canal == "Va2":
        return (c.view(np.uint16) >> 8).astype(np.float64)
    return c.astype(np.float64)


@dataclass
class Medida:
    n: int
    media: float
    rms_ca: float           # RMS da parte variável (desvio padrão populacional)
    freq: float             # frequência da parte variável (Hz); NaN se não houver oscilação
    minimo: float
    maximo: float


def medir(quadros: np.ndarray, canal: str, fs: float = FS) -> Medida:
    x = bruto(quadros, canal)
    n = len(x)
    if n == 0:
        return Medida(0, math.nan, math.nan, math.nan, math.nan, math.nan)
    m = float(x.mean())
    d = x - m
    rms = float(math.sqrt(float(np.mean(d * d))))
    freq = math.nan
    if rms >= 2.0:                       # oscilação de pelo menos 2 bits: subidas com histerese
        h = 0.5 * rms
        est, prim, ult, subidas = 0, -1, -1, 0
        for k, v in enumerate(d):
            if v > h:
                if est < 0:
                    subidas += 1
                    ult = k
                    if prim < 0:
                        prim = k
                est = 1
            elif v < -h:
                est = -1
        if subidas >= 3:                 # períodos inteiros entre a primeira e a última subida
            freq = (subidas - 1) * fs / (ult - prim)
    return Medida(n, m, rms, freq, float(x.min()), float(x.max()))


@dataclass
class Ponto:
    ref: float
    media: float
    rms_ca: float
    freq: float = math.nan
    n: int = 0


@dataclass
class Ajuste:
    angular: float
    linear: float
    r2: float
    residuos: list[float]          # valor calculado − referência, na unidade da grandeza
    ruido: float = math.nan        # corrente: ruído do sensor em bits (RMS)
    avisos: list[str] = field(default_factory=list)

    @property
    def residuo_max(self) -> float:
        return max((abs(r) for r in self.residuos), default=math.nan)


def _verificar(pontos: list[Ponto]) -> None:
    if len(pontos) < MIN_PONTOS:
        raise ValueError(f"São precisos pelo menos {MIN_PONTOS} pontos ({len(pontos)} confirmados).")
    for p in pontos:
        if not all(math.isfinite(v) for v in (p.ref, p.media, p.rms_ca)):
            raise ValueError("Há ponto com valor inválido.")


def ajustar_cc(pontos: list[Ponto]) -> Ajuste:
    """Regressão linear referência = Angular × média do bruto + Linear."""
    _verificar(pontos)
    x = np.array([p.media for p in pontos])
    y = np.array([p.ref for p in pontos])
    if x.max() - x.min() < 10:
        raise ValueError("Os pontos estão muito próximos (menos de 10 bits entre eles): use valores mais afastados.")
    xm, ym = x.mean(), y.mean()
    sxx = float(np.sum((x - xm) ** 2))
    a = float(np.sum((x - xm) * (y - ym))) / sxx
    b = float(ym - a * xm)
    res = a * x + b - y
    sst = float(np.sum((y - ym) ** 2))
    r2 = 1.0 - float(np.sum(res ** 2)) / sst if sst > 0 else math.nan
    aj = Ajuste(a, b, r2, [float(r) for r in res])
    _avisos(aj, y)
    return aj


def ajustar_ca(pontos: list[Ponto], sinal: float = 1.0) -> Ajuste:
    """Corrente CA: RMS² do bruto = a·ref² + b; Angular = sinal/√a; Linear = −Angular × média do bruto."""
    _verificar(pontos)
    y = np.array([p.rms_ca for p in pontos]) ** 2
    x = np.array([p.ref for p in pontos]) ** 2
    if (np.sqrt(x).max() - np.sqrt(x).min()) <= 0:
        raise ValueError("Os pontos têm a mesma corrente: use valores diferentes.")
    xm, ym = x.mean(), y.mean()
    sxx = float(np.sum((x - xm) ** 2))
    a = float(np.sum((x - xm) * (y - ym))) / sxx
    b = float(ym - a * xm)
    if not a > 0:
        raise ValueError("O RMS do bruto não cresce com a corrente: confira a ligação do sensor e os valores.")
    ang = (1.0 if sinal >= 0 else -1.0) / math.sqrt(a)
    lin = -ang * float(np.mean([p.media for p in pontos]))
    calc = np.sqrt(np.maximum(y - b, 0.0) / a)
    res = calc - np.sqrt(x)
    sst = float(np.sum((y - ym) ** 2))
    r2 = 1.0 - float(np.sum((a * x + b - y) ** 2)) / sst if sst > 0 else math.nan
    aj = Ajuste(ang, lin, r2, [float(r) for r in res], ruido=math.sqrt(max(b, 0.0)))
    _avisos(aj, np.sqrt(x))
    for p in pontos:
        if not (FREQ_CA[0] <= p.freq <= FREQ_CA[1]):
            aj.avisos.append(f"O ponto de {_br(p.ref)} A tem frequência {_br(p.freq)} Hz (esperado 60 Hz).")
    return aj


def _br(x: float, casas: int = 1) -> str:
    return "—" if not math.isfinite(x) else f"{x:.{casas}f}".replace(".", ",")


def _avisos(aj: Ajuste, ref: np.ndarray) -> None:
    if not aj.r2 >= R2_MIN:
        aj.avisos.append(f"R² = {aj.r2:.5f} (abaixo de {R2_MIN}): confira os pontos.".replace(".", ","))
    top = float(np.max(np.abs(ref)))
    if top > 0 and aj.residuo_max > RES_MAX * top:
        aj.avisos.append(f"Resíduo máximo de {_br(aj.residuo_max, 3)} ({_br(100 * aj.residuo_max / top)} % do maior valor).")


def ajustar(canal: str, pontos: list[Ponto], angular_atual: float = 1.0) -> Ajuste:
    return ajustar_ca(pontos, angular_atual) if GRANDEZAS[grandeza(canal)][2] == "ca" else ajustar_cc(pontos)


def coeficientes(canal: str, aj: Ajuste, cal_atual: dict | None = None) -> tuple[dict, list[str]]:
    """Chaves do CNF a gravar e avisos (a vazão calibrada é linear: desliga o polinômio)."""
    novos = {f"Angular{canal}": aj.angular, f"Linear{canal}": aj.linear}
    avisos = []
    if grandeza(canal) == "Vz" and cal_atual and int(cal_atual.get("TipoSensorVazao", 0)) != 0:
        n = canal[-1]
        novos.update({f"A2Vz{n}": 0.0, f"A3Vz{n}": 0.0, f"A4Vz{n}": 0.0, "TipoSensorVazao": 0})
        avisos.append("A calibração da vazão é linear: TipoSensorVazao passa a 0 e o polinômio deixa de valer "
                      "também na outra fonte (calibre-a de novo).")
    return novos, avisos


# --------------------------------------------------------------------------- arquivo .CNF
SECAO = {"TipoSensorVazao": "Config"}


def num_cnf(v: float) -> str:
    """Número no estilo do SAPV4.CNF: vírgula decimal, até 8 algarismos significativos."""
    if float(v).is_integer() and abs(v) < 1e9:
        return str(int(v))
    return f"{v:.8g}".replace(".", ",")


def gravar_cnf(texto: str, novos: dict, comentario: str = "") -> str:
    """Troca só as chaves de ``novos`` (sem diferenciar maiúsculas), preserva o resto do arquivo e
    acrescenta as que faltam na seção certa. Linhas terminadas em CRLF, como o arquivo original."""
    linhas = texto.replace("\r\n", "\n").split("\n")
    if linhas and linhas[-1] == "":
        linhas.pop()
    feitos = set()
    for j, ln in enumerate(linhas):
        m = re.match(r"^(\s*)([^=;#\[\]]+?)(\s*=\s*)(.*?)\s*$", ln)
        if not m:
            continue
        chave = next((k for k in novos if k.lower() == m.group(2).strip().lower()), None)
        if chave and chave not in feitos:
            linhas[j] = f"{m.group(1)}{m.group(2)}{m.group(3)}{num_cnf(novos[chave])}"
            feitos.add(chave)
    for k, v in novos.items():
        if k in feitos:
            continue
        sec = SECAO.get(k, "Calibracao")
        pos = next((j for j, ln in enumerate(linhas) if ln.strip().lower() == f"[{sec.lower()}]"), None)
        if pos is None:
            linhas += [f"[{sec}]", f"{k}={num_cnf(v)}"]
        else:
            fim = next((j for j in range(pos + 1, len(linhas)) if linhas[j].strip().startswith("[")), len(linhas))
            while fim > pos + 1 and not linhas[fim - 1].strip():
                fim -= 1
            linhas.insert(fim, f"{k}={num_cnf(v)}")
    if comentario:
        linhas = [f"; {c}" for c in comentario.splitlines()] + linhas
    return "\r\n".join(linhas) + "\r\n"


def comentario(canal: str, pontos: list[Ponto], aj: Ajuste, quando: datetime | None = None) -> str:
    q = (quando or datetime.now()).strftime("%d/%m/%Y %H:%M")
    nome, un, _, _ = GRANDEZAS[grandeza(canal)]
    return (f"{canal} ({nome}) calibrado pelo SAQUES em {q}: {len(pontos)} pontos, R2 {aj.r2:.6f}, "
            f"residuo max {aj.residuo_max:.4g} {un}").replace("ç", "c").replace("ã", "a").replace("õ", "o")


def registro_csv(canal: str, pontos: list[Ponto], aj: Ajuste, anterior: tuple[float, float],
                 quando: datetime | None = None) -> str:
    """Registro da calibração (rastreabilidade): pontos, coeficientes antigos e novos. ';' e vírgula decimal."""
    nome, un, tipo, _ = GRANDEZAS[grandeza(canal)]
    f = lambda v: "" if not math.isfinite(v) else f"{v:.8g}".replace(".", ",")  # noqa: E731
    q = (quando or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    out = [f"Calibracao;{canal};{nome};{un};{'CA 60 Hz (RMS)' if tipo == 'ca' else 'valor estavel (media)'};{q}",
           f"Ponto;Referencia ({un});Media do bruto;RMS do bruto;Frequencia (Hz);Amostras;Calculado ({un});Residuo ({un})"]
    for k, (p, r) in enumerate(zip(pontos, aj.residuos), 1):
        out.append(";".join([str(k), f(p.ref), f(p.media), f(p.rms_ca), f(p.freq), str(p.n), f(p.ref + r), f(r)]))
    out += [f"Angular anterior;{f(anterior[0])}", f"Linear anterior;{f(anterior[1])}",
            f"Angular novo;{f(aj.angular)}", f"Linear novo;{f(aj.linear)}", f"R2;{f(aj.r2)}"]
    out += [f"Aviso;{a}" for a in aj.avisos]
    return "\r\n".join(out) + "\r\n"
