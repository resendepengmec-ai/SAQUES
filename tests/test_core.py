import os
import time
from pathlib import Path

import numpy as np
import pytest

from saques import FS
from saques.acquire import Acquirer
from saques.analysis import transfer_histograms, window_stats, beads
from saques.calibration import Calibration
from saques.device import SimSource, DeviceInfo, candidates
from saques.files import read_aqi, write_aqi, export_inst_txt
from saques.protocol import decode, encode, find_alignment, CHANNELS

HERE = Path(__file__).parent
# Ensaios de exemplo do SAP V4 (pasta exemplos/ do repositório).
SAMPLES = Path(os.environ.get("SAQUES_ENSAIOS", HERE.parent / "exemplos"))
needs_samples = pytest.mark.skipif(not SAMPLES.exists(), reason="ensaios originais ausentes")


@pytest.fixture(scope="module")
def cal():
    return Calibration.load(HERE / "SAPV4.CNF")


def test_cnf_comma_and_leading_dot(cal):
    assert cal["AngularU1"] == pytest.approx(0.00301)
    assert cal["AngularVaP2"] == pytest.approx(0.01733832)   # ",01733832"
    assert cal["IarcoMin"] == 20.0
    assert cal["UbatMin"] == 11.8                              # padrão do executável


def test_encode_decode_roundtrip(cal):
    rng = np.random.default_rng(1)
    n = 5000
    sig = {"U1": rng.uniform(10, 40, n), "I1": rng.uniform(30, 400, n), "Va1": np.full(n, 8.0),
           "Vz1": np.full(n, 15.0), "U2": rng.uniform(10, 40, n), "I2": rng.uniform(30, 400, n),
           "Va2": np.full(n, 5.0), "Vz2": np.full(n, 12.0)}
    d = decode(encode(sig, cal), cal)
    assert np.allclose(d["U1"], sig["U1"], atol=cal["AngularU1"])
    assert np.allclose(d["I1"], sig["I1"], atol=cal["AngularI1"])
    assert np.allclose(d["Va1"], 8.0, atol=cal["AngularVa1"])
    assert np.allclose(d["Va2"], 5.0, atol=cal["AngularVa2"])
    assert np.allclose(d["Vz2"], 12.0, atol=abs(cal["AngularVz2"]))


def test_minimums_zeroed(cal):
    sig = {c: np.full(10, 0.0) for c in CHANNELS}
    sig["I1"][:] = 3.0  # < I1min (5 A)
    d = decode(encode(sig, cal), cal)
    assert np.all(d["I1"] == 0)


@pytest.mark.parametrize("off", range(8))
def test_alignment_detection(cal, off):
    rng = np.random.default_rng(off)
    n = 2000
    sig = {c: rng.uniform(0, 300, n) for c in CHANNELS}
    sig["Va1"] = rng.uniform(2, 20, n)
    sig["Va2"] = rng.uniform(2, 20, n)
    w = encode(sig, cal)[off:]
    best, conf = find_alignment(w)
    assert best == (-off) % 8
    assert conf > 0.5


@needs_samples
def test_read_all_samples():
    for f in sorted(SAMPLES.glob("*.aqi")):
        sig, hdr = read_aqi(f)
        assert len(sig["U1"]) > FS
        assert 0 < np.max(np.abs(sig["I1"])) < 700
        assert len(hdr) == 2436


@needs_samples
def test_fs_confirmed_by_mains_ripple():
    """Retificador trifásico 60 Hz → ripple de 360 Hz; só aparece em 360 Hz se fs = 5000."""
    sig, _ = read_aqi(SAMPLES / "CCC_raiz.aqi")
    i = sig["I1"].astype(float)[:65536]   # canal com offset (sensor em vazio) + ripple da rede
    x = i - i.mean()
    X = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    fr = np.fft.rfftfreq(len(x), 1 / FS)
    sel = (fr > 200) & (fr < 1000)
    assert abs(fr[sel][np.argmax(X[sel])] - 360) < 3


@needs_samples
def test_write_roundtrip(tmp_path):
    src = SAMPLES / "PulsadoER70.aqi"
    sig, hdr = read_aqi(src)
    out = tmp_path / "x.aqi"
    write_aqi(out, sig, hdr)
    assert out.read_bytes() == src.read_bytes()


@needs_samples
def test_pulsed_frequency_histogram():
    sig, _ = read_aqi(SAMPLES / "PulsadoER70.aqi")
    sl = slice(2 * FS, 8 * FS)
    h = transfer_histograms(sig["U1"][sl], sig["I1"][sl])
    # pulsado ~65 Hz (pico do espectro) → período ~15,3 ms entre pulsos
    # espectro: 65,3 Hz → 6 s contêm ~392 pulsos; picos de corrente devem bater
    assert 385 <= h["Ip"].total <= 400


@needs_samples
def test_means_and_beads(cal):
    sig, _ = read_aqi(SAMPLES / "cc1.aqi")
    st = window_stats(sig, 1, 1.0)
    assert len(st["Im"]) == 4
    assert 100 < st["Im"][1] < 250
    assert beads(st)


@needs_samples
def test_export_txt(tmp_path):
    sig, _ = read_aqi(SAMPLES / "cc1.aqi")
    p = tmp_path / "e.txt"
    export_inst_txt(p, {k: v[:3] for k, v in sig.items()})
    first = p.read_text(encoding="latin-1").splitlines()[1].split("\t")
    assert first[0] == "2,0000E-04" and len(first) == 9


def test_acquirer_with_simulator(cal):
    n = 3 * FS
    t = np.arange(n) / FS
    sig = {c: np.zeros(n) for c in CHANNELS}
    sig["U1"] = 25 + 5 * np.sin(2 * np.pi * 50 * t)
    sig["I1"] = 200 + 50 * np.sin(2 * np.pi * 50 * t)
    sig["Va1"] = np.full(n, 6.0)
    acq = Acquirer(cal)
    acq.start(SimSource(sig, cal, speed=4.0, misalign=3))
    deadline = time.time() + 5
    while acq.total < 2 * FS and time.time() < deadline:
        time.sleep(0.05)
    acq.stop()
    assert acq.total >= 2 * FS
    w = acq.latest(1.0)
    assert abs(np.mean(w["I1"]) - 200) < 2
    m = acq.mean_series(1)
    assert len(m["Im"]) >= 1 and abs(m["Im"][0] - 200) < 2


def test_device_candidates_prefer_exclusive():
    devs = [DeviceInfo(0, "Microfone (Realtek)", "MME", 2, 44100),
            DeviceInfo(1, "Microfone (IMC ENG. SAPV4.)", "MME", 1, 32000),
            DeviceInfo(2, "Microfone (IMC ENG. SAPV4.)", "Windows WASAPI", 1, 32000),
            DeviceInfo(3, "Microfone (IMC ENG. SAPV4.)", "Windows WDM-KS", 1, 32000)]
    c = candidates(devs)
    assert [(d.index, e) for d, e in c] == [(2, True), (3, False), (2, False), (1, False)]


@pytest.mark.parametrize("off", range(8))
def test_alignment_with_idle_channels(cal, off):
    """Antes de soldar: arame e gás em zero — w3 e w7 não podem ser confundidos."""
    n = 2000
    sig = {c: np.zeros(n) for c in CHANNELS}
    sig["U1"] = np.full(n, 60.0)   # tensão em vazio
    w = encode(sig, cal)[off:]
    best, conf = find_alignment(w, cal)
    assert best == (-off) % 8
    assert conf > 0.5


def test_realign_after_dropped_words(cal):
    """Descarte de 3 palavras no meio do fluxo não pode corromper o resto da sessão."""
    n = 4 * FS
    sig = {c: np.zeros(n) for c in CHANNELS}
    sig["U1"] = np.full(n, 30.0)
    sig["I1"] = np.full(n, 250.0)
    acq = Acquirer(cal)
    src = SimSource(sig, cal, speed=8.0)
    words = src.words
    cut = 2 * FS * 8 + 3                      # perde 3 palavras após 2 s
    src.words = np.concatenate((words[:cut - 3], words[cut:]))
    orig_push = src._push

    def push(w, state={"n": 0}):
        state["n"] += len(w)
        if state["n"] > cut:
            src.dropped = 3                   # sinaliza a perda, como a fila real faria
        orig_push(w)
    src._push = push
    acq.start(src)
    deadline = time.time() + 5
    while acq.total < 3.5 * FS and time.time() < deadline:
        time.sleep(0.05)
    acq.stop()
    w = acq.latest(1.0)
    assert abs(np.median(w["I1"]) - 250) < 2 and abs(np.median(w["U1"]) - 30) < 1


def test_trigger_stops_acquisition(cal):
    n = 3 * FS
    sig = {c: np.zeros(n) for c in CHANNELS}
    sig["I1"][int(1.5 * FS):] = 200.0
    acq = Acquirer(cal)
    acq.trigger.enabled, acq.trigger.channel, acq.trigger.level = True, "I1", 100.0
    acq.trigger.window_s = 0.2
    acq.start(SimSource(sig, cal, speed=4.0, loop=False))
    deadline = time.time() + 5
    while acq.status.running and time.time() < deadline:
        time.sleep(0.05)
    assert acq.status.triggered_at == pytest.approx(1.5, abs=0.001)
    assert not acq.status.running


@needs_samples
def test_channel_order_gas_vs_wire():
    """Arame zera sem arco; gás fica constante (pré/pós-vazão) — confirma a ordem do arquivo."""
    sig, _ = read_aqi(SAMPLES / "t4.aqi")
    arc = sig["I1"] > 20
    assert sig["Va1"][~arc].mean() < 0.5 < sig["Va1"][arc].mean()
    assert abs(sig["Vz1"][arc].mean() - sig["Vz1"][~arc].mean()) < 0.5


@needs_samples
def test_info_block_and_aqm(tmp_path):
    from saques.files import header_info, make_header, read_aqm, write_aqm, header_info
    _, hdr = read_aqi(SAMPLES / "cc1.aqi")
    info = header_info(hdr)
    assert info["fonte1"]["Material do arame"] == "E70S6"
    info["obs"] = ("Ensaio de teste", "")
    assert header_info(make_header(info))["obs"][0] == "Ensaio de teste"
    means, dt, _ = read_aqm(SAMPLES / "cc1.aqm")
    assert dt == 1.0 and 100 < np.max(means[1]["Im"]) < 300
    out = tmp_path / "m.aqm"
    write_aqm(out, means, dt, info)
    back, _, _ = read_aqm(out)
    assert np.allclose(back[1]["Im"], means[1]["Im"], atol=1e-3)


@needs_samples
def test_short_circuit_events_consistent():
    """Com retenção de 1 ms, cada curto gera um período e um pico de corrente."""
    sig, _ = read_aqi(SAMPLES / "CCI309.aqi")
    h = transfer_histograms(sig["U1"][25000:60000], sig["I1"][25000:60000])
    assert h["T"].total == h["Tc"].total == h["Ip"].total
    assert 15 < h["T"].mean < 21


@needs_samples
def test_autoteste_todos_os_exemplos(tmp_path, monkeypatch):
    """O modo --autoteste (usado no executável e na CI) analisa todos os ensaios da pasta."""
    import importlib.util
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("SAQUES_DATA", str(tmp_path / "dados"))
    monkeypatch.chdir(tmp_path)
    try:
        import sounddevice  # noqa: F401
    except Exception:  # CI Linux sem servidor de áudio: o PortAudio é testado no autoteste do .exe no Windows
        import sys
        import types
        stub = types.ModuleType("sounddevice")
        stub.get_portaudio_version = lambda: (0, "indisponível neste ambiente")
        stub.query_devices = lambda *a, **k: []
        stub.query_hostapis = lambda *a, **k: []
        monkeypatch.setitem(sys.modules, "sounddevice", stub)
    spec = importlib.util.spec_from_file_location("saques_main", HERE.parent / "main.py")
    main = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(main)
    assert main.autoteste([str(SAMPLES)]) == 0
    texto = (tmp_path / "saques_autoteste.txt").read_text(encoding="utf-8")
    n = len([p for p in SAMPLES.iterdir() if p.suffix.lower() in (".aqi", ".aqm")])
    assert texto.count("OK  ensaio ") == n == 11
    assert texto.rstrip().endswith("RESULTADO: OK")
