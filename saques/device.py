"""Fontes de dados: hardware SAP V4 (via áudio USB) e simulador (reprodução de .aqi).

Por que o original falha no Windows 10/11 (ver relatório): ele procura o dispositivo
com strncmp(szPname, "IMC ENG. SAPV4.", 15) — exige que o nome COMECE com o texto,
mas o Windows moderno nomeia a entrada "Microfone (IMC ENG. SAPV4.)" — e abre a
entrada em modo compartilhado (waveIn), sujeito a privacidade do microfone,
volume, AGC/“aprimoramentos” e reamostragem, que corrompem um fluxo digital.

Aqui: busca por substring, tentativa em WASAPI exclusivo → WDM-KS → WASAPI
compartilhado → MME, e validação do fluxo (alinhamento + taxa medida).
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass

import numpy as np

from . import FS, WORDS_PER_FRAME
from .calibration import Calibration
from .protocol import encode

NAME_HINTS = ("imc eng", "sapv4", "sap v4")


@dataclass
class DeviceInfo:
    index: int
    name: str
    hostapi: str
    channels: int
    default_rate: float

    @property
    def is_sap(self) -> bool:
        n = self.name.lower()
        return any(h in n for h in NAME_HINTS)

    def label(self) -> str:
        return f"[{self.hostapi}] {self.name} ({self.channels} ch, {self.default_rate:.0f} Hz)"


def list_input_devices() -> list[DeviceInfo]:
    try:
        import sounddevice as sd
    except Exception:  # PortAudio ausente
        return []
    apis = sd.query_hostapis()
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            out.append(DeviceInfo(i, d["name"], apis[d["hostapi"]]["name"],
                                  d["max_input_channels"], d["default_samplerate"]))
    return out


def candidates(devs: list[DeviceInfo]) -> list[tuple[DeviceInfo, bool]]:
    """Lista (dispositivo, exclusivo) na ordem de preferência para o SAQUES."""
    order = {("Windows WASAPI", True): 0, ("Windows WDM-KS", False): 1,
             ("Windows WASAPI", False): 2, ("MME", False): 3, ("Windows DirectSound", False): 4}
    res = []
    for d in (d for d in devs if d.is_sap):
        res.append((d, False))
        if d.hostapi == "Windows WASAPI":
            res.append((d, True))
    return sorted(res, key=lambda t: order.get((t[0].hostapi, t[1]), 9))


class Source:
    """Interface: entrega blocos de palavras int16 em `self.q`."""
    description = ""

    def __init__(self):
        self.q: queue.Queue[np.ndarray] = queue.Queue(maxsize=2000)
        self.overflows = 0
        self.dropped = 0

    def _push(self, words: np.ndarray):
        try:
            self.q.put_nowait(words)
        except queue.Full:
            self.dropped += len(words)

    def start(self): ...
    def stop(self): ...


class AudioSource(Source):
    RATES = (None, 32000, 40000, 48000, 44100)

    def __init__(self, dev: DeviceInfo, exclusive: bool, rate: float | None = None):
        super().__init__()
        self.dev, self.exclusive, self.rate = dev, exclusive, rate
        self.stream = None

    def start(self):
        import sounddevice as sd
        extra = None
        if self.dev.hostapi == "Windows WASAPI":
            extra = sd.WasapiSettings(exclusive=self.exclusive)
        errors = []
        rates = (self.rate,) if self.rate else self.RATES
        for r in rates:
            rate = r or self.dev.default_rate
            try:
                self.stream = sd.InputStream(
                    device=self.dev.index, samplerate=rate, channels=1, dtype="int16",
                    latency="low", extra_settings=extra, callback=self._cb)
                self.stream.start()
                self.rate = rate
                mode = "exclusivo" if self.exclusive else "compartilhado"
                self.description = f"{self.dev.hostapi} {mode}, {rate:.0f} Hz declarados"
                return
            except Exception as e:  # tenta próxima taxa
                errors.append(f"{rate:.0f} Hz: {e}")
                self.stream = None
        raise RuntimeError("; ".join(errors))

    def _cb(self, indata, frames, t, status):
        if status.input_overflow:
            self.overflows += 1
        self._push(indata[:, 0].copy())

    def stop(self):
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None


class SimSource(Source):
    """Reproduz sinais (ex.: de um .aqi) codificados como o hardware enviaria."""

    def __init__(self, signals: dict[str, np.ndarray], cal: Calibration, loop: bool = True,
                 speed: float = 1.0, misalign: int = 0):
        super().__init__()
        self.words = encode(signals, cal)
        if misalign:
            self.words = self.words[misalign:]
        self.loop, self.speed = loop, speed
        self._run = threading.Event()
        self._th = None
        self.description = "Simulador (reprodução de arquivo)"

    def start(self):
        self._run.set()
        self._th = threading.Thread(target=self._worker, daemon=True)
        self._th.start()

    def _worker(self):
        block = 500 * WORDS_PER_FRAME  # 100 ms
        pos, t0, sent = 0, time.perf_counter(), 0
        while self._run.is_set():
            due = (time.perf_counter() - t0) * FS * WORDS_PER_FRAME * self.speed
            while sent + block <= due and self._run.is_set():
                chunk = self.words[pos: pos + block]
                if len(chunk) < block:
                    if not self.loop:
                        self._run.clear()
                        break
                    pos = 0
                    chunk = self.words[:block]
                self._push(chunk)
                pos += block
                sent += block
            time.sleep(0.02)

    def stop(self):
        self._run.clear()
        if self._th:
            self._th.join(timeout=1)


def open_best(devs: list[DeviceInfo] | None = None) -> tuple[Source | None, list[str]]:
    """Abre o SAQUES no melhor modo disponível. Retorna (fonte, log de tentativas)."""
    log = []
    devs = list_input_devices() if devs is None else devs
    cands = candidates(devs)
    if not cands:
        log.append("Nenhum dispositivo de entrada com nome 'IMC ENG. SAPV4.' encontrado.")
        return None, log
    for dev, excl in cands:
        src = AudioSource(dev, excl)
        try:
            src.start()
            log.append(f"OK: {dev.label()} — {src.description}")
            return src, log
        except Exception as e:
            log.append(f"Falhou: {dev.label()} {'excl.' if excl else ''} — {e}")
    return None, log
