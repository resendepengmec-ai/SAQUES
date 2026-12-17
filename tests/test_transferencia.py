"""Caracterização automática da transferência metálica (saques/transferencia.py)."""
import math
import os
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from saques import FS
from saques.transferencia import (Parametros, classificar, classificar_ensaio, faixa_arco, medidas,
                                  SEM_PREDOMINANCIA)

HERE = Path(__file__).parent
SAMPLES = Path(os.environ.get("SAQUES_ENSAIOS", HERE.parent / "exemplos"))
needs_samples = pytest.mark.skipif(not SAMPLES.exists(), reason="ensaios originais ausentes")
P = Parametros()
RNG_SEED = 20261217


# ----------------------------------------------------------------- ensaios reais (seção 5 do prompt)
# (arquivo, fonte, modo predominante, janelas mínimas do modo, total esperado de janelas com arco)
REAIS = [
    ("CCC_raiz", 1, "sem_arco", None, 0),
    ("CCC_raiz", 2, "curto_circuito", 12, 12),
    ("CCI309", 1, "curto_circuito", 17, 17),
    ("SST", 1, "curto_circuito", 17, 17),
    ("cc1", 1, "curto_circuito", 3, 3),
    ("PulsadoER70", 1, "pulsado", 8, 8),
    ("t4", 1, "pulsado", 19, 19),               # rótulo da inspeção da forma de onda (pulsado térmico)
    ("Duplo_Arame", 1, "pulsado", 7, 7),
    ("Duplo_Arame", 2, "pulsado", 6, 7),        # uma janela "misto"
    ("plasma_mig3ok", 1, "pulsado", 11, 11),
    ("MIG_AC_AL", 1, "ca", 20, 20),
    ("MIG_AC_INCONEL", 1, "ca", 13, 13),
]


def _ensaio(nome, f):
    from saques.files import read_aqi
    s, _ = read_aqi(SAMPLES / f"{nome}.aqi")
    u, i = s[f"U{f}"], s[f"I{f}"]
    a, b = faixa_arco(i, P)
    return classificar_ensaio(u[a:b], i[a:b], P)


@needs_samples
@pytest.mark.parametrize("nome,f,modo,min_modo,com_arco", REAIS)
def test_ensaios_reais(nome, f, modo, min_modo, com_arco):
    r = _ensaio(nome, f)
    assert r["predominante"] == modo
    cont = Counter(j.modo for j in r["janelas"])
    if modo == "sem_arco":
        assert r["janelas"] and set(cont) == {"sem_arco"}
        return
    # a contagem pode variar em 1 janela conforme o recorte
    assert abs(r["com_arco"] - com_arco) <= 1
    assert cont[modo] >= min_modo - 1
    assert r["percentual"][modo] > P.predominancia


@needs_samples
def test_plasma_fonte2_nao_e_mig():
    """Fonte 2 do plasma_mig3ok é plasma (sem metal de adição): cai em sem_curto, nunca em um modo de MIG."""
    r = _ensaio("plasma_mig3ok", 2)
    modos = {j.modo for j in r["janelas"]}
    assert modos <= {"sem_curto", "indeterminado", "sem_arco"}
    assert r["predominante"] == "sem_curto"


@needs_samples
def test_ivcc_so_em_curto_circuito():
    r = _ensaio("CCI309", 1)
    for j in r["janelas"]:
        assert j.modo == "curto_circuito" and math.isfinite(j.medidas["ivcc"]) and j.medidas["ivcc"] > 0
    for j in _ensaio("PulsadoER70", 1)["janelas"]:
        assert math.isnan(j.medidas["ivcc"])


# ----------------------------------------------------------------- sinais sintéticos (semente fixa)
def _ruido(n, sd, rng):
    return rng.normal(0.0, sd, n)


def sintetico(tipo, seg=3.0, seed=RNG_SEED):
    rng = np.random.default_rng(seed)
    n = int(seg * FS)
    q = np.arange(n)
    if tipo == "curto":            # 10 ms: 8 ms de arco (22 V, 150 A) e 2 ms de curto (3 V, 250 A)
        c = (q % 50) >= 40
        u, i = np.where(c, 3.0, 22.0), np.where(c, 250.0, 150.0)
    elif tipo == "pulsado":        # 100 Hz: 2 ms de pulso (32 V, 350 A) e base (22 V, 60 A)
        pz = (q % 50) < 10
        u, i = np.where(pz, 32.0, 22.0), np.where(pz, 350.0, 60.0)
    elif tipo == "pulsado_termico":  # blocos de 10 pulsos com período de 13,2 ms e de 24,8 ms
        u, i = np.full(n, 22.0), np.full(n, 60.0)
        k, bloco = 0, 0
        while k < n:
            per = 66 if (bloco // 10) % 2 == 0 else 124
            i[k:k + 10], u[k:k + 10] = 350.0, 32.0
            k += per
            bloco += 1
    elif tipo == "ca":             # onda quadrada de 60 Hz, ±150 A e ±20 V
        sgn = np.where((q % 84) < 42, 1.0, -1.0)
        u, i = 20.0 * sgn, 150.0 * sgn
    elif tipo == "misto":          # corrente quase constante (250 A, 30 V) com 5 curtos/s de 2 ms, sem pico
        u, i = np.full(n, 30.0), np.full(n, 250.0)
        for k in range(0, n, FS // 5):
            u[k + 100:k + 110] = 3.0
    elif tipo == "globular":       # sem curto; corrente 200 A com DP de 12 %
        u, i = np.full(n, 30.0), 200.0 * (1 + _ruido(n, 0.12, rng))
    elif tipo == "goticular":      # sem curto; corrente 250 A com DP de 3 %
        u, i = np.full(n, 30.0), 250.0 * (1 + _ruido(n, 0.03, rng))
    else:
        raise ValueError(tipo)
    if tipo not in ("globular", "goticular"):
        u = u + _ruido(n, 0.3, rng)
        i = i + _ruido(n, 2.0, rng)
    return u, i


@pytest.mark.parametrize("tipo,modo", [("curto", "curto_circuito"), ("pulsado", "pulsado"),
                                       ("pulsado_termico", "pulsado"), ("ca", "ca"), ("misto", "misto"),
                                       ("globular", "sem_curto"), ("goticular", "sem_curto")])
def test_sinteticos_sem_x(tipo, modo):
    r = classificar_ensaio(*sintetico(tipo), P)
    assert {j.modo for j in r["janelas"]} == {modo}, [j.motivo for j in r["janelas"]]
    assert r["predominante"] == modo


@pytest.mark.parametrize("tipo,modo", [("globular", "globular"), ("goticular", "goticular")])
def test_sinteticos_com_x(tipo, modo):
    px = Parametros(x_dp=8.0)                     # X é do usuário; 8 % só para o teste
    r = classificar_ensaio(*sintetico(tipo), px)
    assert {j.modo for j in r["janelas"]} == {modo}
    # X não muda o resultado dos modos decididos antes dele
    assert classificar(*sintetico("curto", 1.0), px).modo == "curto_circuito"


def test_pulsado_termico_rejeitado_pelo_cv_global():
    """O CV global dos períodos é alto (dois períodos), mas a variação local é baixa: segue pulsado."""
    m = medidas(*sintetico("pulsado_termico", 1.0), P)
    assert m["reg_pulso"] < P.reg_pulso_max


def test_motivo_tem_os_numeros():
    r = classificar(*sintetico("curto", 1.0), P)
    assert r.motivo.startswith("Curto-circuito: Fcc 20,")
    assert "curtos/s" in r.motivo and "% dos picos ligados a curto" in r.motivo
    assert classificar(*sintetico("goticular", 1.0), P).motivo.endswith("exige calibração do limiar X")


def test_sem_predominancia():
    u1, i1 = sintetico("curto", 2.0)
    u2, i2 = sintetico("pulsado", 2.0)
    r = classificar_ensaio(np.concatenate((u1, u2)), np.concatenate((i1, i2)), P)
    assert r["percentual"]["curto_circuito"] == 50 and r["predominante"] == SEM_PREDOMINANCIA


# ----------------------------------------------------------------- bordas
def test_sinal_vazio_e_janela_curta():
    assert classificar(np.zeros(0), np.zeros(0), P).modo == "indeterminado"
    r = classificar_ensaio(np.zeros(0), np.zeros(0), P)
    assert r["janelas"] == [] and r["predominante"] == "indeterminado"
    u, i = sintetico("curto", 0.1)
    assert classificar(u, i, P).modo == "indeterminado"
    assert "janela curta" in classificar(u, i, P).motivo


def test_ultima_janela_incompleta_descartada():
    r = classificar_ensaio(*sintetico("curto", 2.6), P)
    assert len(r["janelas"]) == 2 and r["janelas"][-1].t1 == pytest.approx(2.0)


def test_corrente_constante():
    r = classificar(np.full(FS, 28.0), np.full(FS, 220.0), P)
    assert r.modo == "sem_curto" and r.medidas["dp_i"] == 0 and r.medidas["f_curto"] == 0


def test_nan():
    u, i = sintetico("curto", 1.0)
    i[100] = np.nan
    r = classificar(u, i, P)
    assert r.modo == "indeterminado" and "inválidos" in r.motivo


def test_curto_continuo():
    """Arame colado (curto o tempo todo): não há arco, então "sem_arco", não "curto_circuito"."""
    r = classificar(np.full(FS, 2.0), np.full(FS, 300.0), P)
    assert r.modo == "sem_arco"


def test_polaridade_invertida():
    u, i = sintetico("curto", 1.0)
    r = classificar(-u, -i, P)
    assert r.modo == "curto_circuito" and r.medidas["frac_pos"] == 0


@pytest.mark.parametrize("largura,conta", [(1, 0), (2, 1)])
def test_curto_de_1_e_2_amostras(largura, conta):
    u = np.full(FS, 25.0)
    i = np.full(FS, 200.0)
    for k in range(500, FS, 1000):
        u[k:k + largura] = 2.0
    m = medidas(u, i, P)
    assert m["n_curtos"] == conta * 5 and m["fcc"] == pytest.approx(100 * conta * 5 * largura / FS)


def test_nan_nao_satisfaz_regra():
    """Medidas indefinidas (assoc e reg_pulso sem subidas) não disparam pulsado nem curto-circuito."""
    m = medidas(np.full(FS, 28.0), np.full(FS, 220.0), P)
    assert math.isnan(m["assoc"]) and math.isnan(m["reg_pulso"])


# ----------------------------------------------------------------- desempenho
def test_desempenho_600_s():
    u, i = sintetico("curto", 600.0)
    t = time.perf_counter()
    r = classificar_ensaio(u, i, P)
    dt = time.perf_counter() - t
    assert len(r["janelas"]) == 600
    print(f"\n600 s classificados em {dt:.2f} s ({1000 * dt / 600:.2f} ms por janela)")
    assert dt < 10


def test_csv_janelas():
    from saques.transferencia import csv_janelas
    r = classificar_ensaio(*sintetico("curto", 2.0), P)
    txt = csv_janelas(r["janelas"], 1)
    linhas = txt.strip().split("\r\n")
    assert len(linhas) == 3 and linhas[0].startswith("Fonte;Inicio (s);Fim (s);Modo;Fcc (%)")
    cel = linhas[1].split(";")
    assert cel[:4] == ["1", "0", "1", "curto_circuito"] and cel[4] == "20"
    assert linhas[1].endswith('"') and "." not in ";".join(cel[:-1])


@needs_samples
def test_aba_transferencia(monkeypatch):
    """A aba classifica o trecho com arco, respeita "outro processo" e o rótulo ao vivo exige 3 janelas iguais."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from saques.acquire import Acquirer
    from saques.calibration import Calibration
    from saques.files import read_aqi
    from saques.ui.aba_transferencia import AbaTransferencia, NAO_CLASSIFICAR
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    acq = Acquirer(Calibration())
    acq.load_signals(read_aqi(SAMPLES / "MIG_AC_AL.aqi")[0])
    aba = AbaTransferencia(acq, HERE)
    aba.sugerir()
    aba.classificar()
    assert aba.rotulo.text().startswith("Fonte 1: Corrente alternada") and aba.tab.rowCount() == 20
    aba.x.setText("0")
    aba.classificar()
    assert "Limiar X inválido" in aba.motivo.text()
    aba.x.setText("")
    aba.proc.setCurrentText(NAO_CLASSIFICAR)
    aba.classificar()
    assert "não classificada" in aba.rotulo.text() and aba.processo[1] == NAO_CLASSIFICAR
    aba.proc.setCurrentText("MIG/MAG")
    aba.zerar_vivo()
    aba.atualizar_vivo()
    aba.atualizar_vivo()
    assert aba.rotulo_vivo[1] is None              # 2 janelas iguais ainda não trocam o rótulo
    aba.atualizar_vivo()
    assert aba.rotulo_vivo[1] in ("ca", "sem_arco")
    app.processEvents()
