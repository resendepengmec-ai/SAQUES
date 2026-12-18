"""Calibração dos sensores: medida do bruto, ajustes CC e CA, gravação do SAPV4.CNF."""
import math
from pathlib import Path

import numpy as np
import pytest

from saques import FS, calibrar as cb
from saques.calibration import Calibration

CNF = Path(__file__).with_name("SAPV4.CNF")


def quadros(n, **col):
    q = np.zeros((n, 8), np.int16)
    for k, v in col.items():
        q[:, int(k[1:])] = np.asarray(v)
    return q


def test_bruto_separa_bytes_da_velocidade():
    q = quadros(10, w3=np.full(10, (200 << 8) | 37, np.uint16).view(np.int16))
    assert cb.bruto(q, "Va1").tolist() == [37.0] * 10
    assert cb.bruto(q, "Va2").tolist() == [200.0] * 10


def test_medir_cc_e_ca():
    n = 2 * FS
    t = np.arange(n) / FS
    q = quadros(n, w0=np.full(n, 1234), w1=np.rint(100 + 800 * math.sqrt(2) * np.sin(2 * np.pi * 60 * t)))
    m = cb.medir(q, "U1")
    assert m.media == 1234 and m.rms_ca == 0 and math.isnan(m.freq)
    m = cb.medir(q, "I1")
    assert m.media == pytest.approx(100, abs=0.5)
    assert m.rms_ca == pytest.approx(800, rel=1e-3)
    assert m.freq == pytest.approx(60, abs=0.05)


def test_ajuste_cc_recupera_coeficientes():
    a, b = 0.00301, -0.05
    refs = [10.0, 25.0, 40.0, 55.0]
    pts = [cb.Ponto(r, (r - b) / a, 0.0) for r in refs]
    aj = cb.ajustar_cc(pts)
    assert aj.angular == pytest.approx(a, rel=1e-9) and aj.linear == pytest.approx(b, abs=1e-9)
    assert aj.r2 == pytest.approx(1.0) and aj.avisos == []


def test_ajuste_cc_exige_tres_pontos_afastados():
    with pytest.raises(ValueError, match="3 pontos"):
        cb.ajustar_cc([cb.Ponto(1, 10, 0), cb.Ponto(2, 20, 0)])
    with pytest.raises(ValueError, match="próximos"):
        cb.ajustar_cc([cb.Ponto(1, 10, 0), cb.Ponto(2, 12, 0), cb.Ponto(3, 14, 0)])


def test_ajuste_cc_avisa_ponto_fora():
    pts = [cb.Ponto(r, r * 100, 0) for r in (10, 20, 30)] + [cb.Ponto(40, 3000, 0)]
    aj = cb.ajustar_cc(pts)
    assert any("R²" in a for a in aj.avisos)


def test_ajuste_ca_com_ruido_e_sinal():
    ang, ruido = 0.0183, 6.0
    pts = []
    for i in (50.0, 100.0, 200.0):
        rms = math.sqrt((i / ang) ** 2 + ruido ** 2)
        pts.append(cb.Ponto(i, 12.0, rms, 60.0, FS))
    aj = cb.ajustar_ca(pts, sinal=-1)
    assert aj.angular == pytest.approx(-ang, rel=1e-9)
    assert aj.linear == pytest.approx(ang * 12.0, rel=1e-9)
    assert aj.ruido == pytest.approx(ruido, rel=1e-6)
    assert max(abs(r) for r in aj.residuos) < 1e-9 and aj.avisos == []


def test_ajuste_ca_avisa_frequencia():
    pts = [cb.Ponto(i, 0, i * 50, f, FS) for i, f in ((50, 60), (100, 50), (150, 60))]
    aj = cb.ajustar_ca(pts)
    assert any("frequência" in a for a in aj.avisos)


def test_fluxo_completo_sinal_sintetico():
    """Gera os brutos pela calibração real, mede e ajusta: deve voltar aos coeficientes do CNF."""
    cal = Calibration.load(CNF)
    t = np.arange(FS) / FS
    pts_u, pts_i = [], []
    for u in (10.0, 20.0, 40.0):
        q = quadros(FS, w0=np.rint((u - cal["LinearU1"]) / cal["AngularU1"]))
        m = cb.medir(q, "U1")
        pts_u.append(cb.Ponto(u, m.media, m.rms_ca, m.freq, m.n))
    for i in (60.0, 120.0, 240.0):
        x = i * math.sqrt(2) * np.sin(2 * np.pi * 60 * t)
        q = quadros(FS, w1=np.rint((x - cal["LinearI1"]) / cal["AngularI1"]))
        m = cb.medir(q, "I1")
        pts_i.append(cb.Ponto(i, m.media, m.rms_ca, m.freq, m.n))
    au = cb.ajustar("U1", pts_u)
    assert au.angular == pytest.approx(cal["AngularU1"], rel=2e-4)
    ai = cb.ajustar("I1", pts_i, cal["AngularI1"])
    assert ai.angular == pytest.approx(cal["AngularI1"], rel=2e-3)


def test_gravar_cnf_preserva_e_troca():
    texto = CNF.read_text("latin-1")
    novo = cb.gravar_cnf(texto, {"AngularU1": 0.0031234, "linearu1": -0.5, "NovaChave": 2.5,
                                 "TipoSensorVazao": 0}, "teste")
    assert novo.startswith("; teste\r\n")
    p = Path(__file__).parent / "_tmp_cal.CNF"
    try:
        p.write_text(novo, "latin-1")
        c = Calibration.load(p)
    finally:
        p.unlink()
    assert c["AngularU1"] == pytest.approx(0.0031234) and c["LinearU1"] == -0.5
    original = Calibration.load(CNF)
    for k in ("AngularI1", "LinearI1", "AngularU2", "U1min", "IarcoMin"):
        assert c[k] == original[k]
    assert "AngularU1=0,0031234" in novo.replace(" ", "")
    assert sum(1 for ln in novo.splitlines() if ln.lower().startswith("angularu1")) == 1


def test_num_cnf():
    assert cb.num_cnf(0.00301) == "0,00301"
    assert cb.num_cnf(-12.0) == "-12"
    assert cb.num_cnf(1 / 3) == "0,33333333"


def test_vazao_desliga_polinomio():
    novos, av = cb.coeficientes("Vz1", cb.Ajuste(0.01, 2.0, 1.0, []), {"TipoSensorVazao": 1})
    assert novos["TipoSensorVazao"] == 0 and novos["A4Vz1"] == 0 and av
    novos, av = cb.coeficientes("Vz1", cb.Ajuste(0.01, 2.0, 1.0, []), {"TipoSensorVazao": 0})
    assert set(novos) == {"AngularVz1", "LinearVz1"} and not av


def test_registro_csv():
    pts = [cb.Ponto(r, r * 100, 0, math.nan, 5000) for r in (10, 20, 30)]
    aj = cb.ajustar_cc(pts)
    txt = cb.registro_csv("U1", pts, aj, (0.003, 0.0))
    assert txt.splitlines()[0].startswith("Calibracao;U1;Tensão;V")
    assert "Angular novo;0,01" in txt


def test_acquirer_raw_latest():
    from saques.acquire import Acquirer
    acq = Acquirer(Calibration())
    w = np.arange(8 * 30000, dtype=np.int64).astype(np.int16)
    acq._aligned = True
    acq._feed(w)
    r = acq.raw_latest(1.0)
    assert r.shape == (FS, 8)
    assert np.array_equal(r.reshape(-1), w[-FS * 8:])


def test_aba_calibracao_fluxo(tmp_path, monkeypatch):
    """Janela real (offscreen): 3 pontos de tensão com bruto sintético, ajuste, gravação e recarga do CNF."""
    import sys
    import types
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    try:
        import sounddevice  # noqa: F401
    except Exception:
        stub = types.ModuleType("sounddevice")
        stub.query_devices = lambda *a, **k: []
        stub.query_hostapis = lambda *a, **k: []
        monkeypatch.setitem(sys.modules, "sounddevice", stub)
    from PySide6 import QtWidgets
    from saques.ui.main_window import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    cnf = tmp_path / "SAPV4.CNF"
    cnf.write_bytes(CNF.read_bytes())
    w = MainWindow(tmp_path, Path(__file__).parent.parent / "saques" / "assets", cnf)
    aba = w.aba_cal
    assert w.tabs.tabText(8) == "Calibração"
    aba.fonte.setCurrentIndex(1)                     # U2
    w.live = True
    w.acq._aligned = True
    for u, raw in ((10.0, 3000), (30.0, 9000), (50.0, 15000)):
        w.acq._feed(quadros(FS * 2, w4=np.full(FS * 2, raw)).reshape(-1))
        aba.ref.setText(f"{u:.1f}".replace(".", ","))
        aba.confirmar()
    assert aba.ajuste and aba.ajuste.angular == pytest.approx(1 / 300) and aba.bt_salvar.isEnabled()
    assert aba.salvar(perguntar=False) == cnf
    c = Calibration.load(cnf)
    assert c["AngularU2"] == pytest.approx(1 / 300) and c["LinearU2"] == pytest.approx(0, abs=1e-9)
    assert c["AngularU1"] == Calibration.load(CNF)["AngularU1"]
    assert w.cal["AngularU2"] == pytest.approx(1 / 300) and w.acq.cal is w.cal
    assert list(tmp_path.glob("SAPV4.CNF.bak-*")) and list(tmp_path.glob("calibracao_U2_*.csv"))
    w.acq.stop()
    w.close()
