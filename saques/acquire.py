"""Motor de aquisição: consome a fonte, alinha quadros, decodifica e armazena.

- Sinais instantâneos: buffer circular dos últimos 600 s (8 canais float32, ~96 MB).
- Médias/eficazes: amostras de 1 s (ou 0,1 s) acumuladas sem limite prático (80 h ≈ 9 MB).
- Gatilho (trigger) por nível em U ou I, e aquisição única (para em 600 s).
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from . import FS, WORDS_PER_FRAME
from .analysis import WeldInfo, window_stats
from .calibration import Calibration
from .device import Source
from .protocol import CHANNELS, battery_voltage, decode, find_alignment

MAX_SECONDS = 600
RAW_SECONDS = 4          # brutos guardados para a calibração (~320 kB)


@dataclass
class Trigger:
    enabled: bool = False
    channel: str = "U1"       # U1, I1, U2, I2
    above: bool = True        # "Maior que" / "Menor que"
    level: float = 35.0
    position: float = 0.5     # posição do evento na janela (0..1)
    window_s: float = 1.0


@dataclass
class Status:
    running: bool = False
    t: float = 0.0                 # tempo adquirido (s)
    frames_per_s: float = 0.0      # taxa medida (esperado 5000)
    align_offset: int = 0
    align_conf: float = 0.0
    battery_v: float = float("nan")
    dropped_words: int = 0
    overflows: int = 0
    triggered_at: float | None = None
    source: str = ""
    messages: list = field(default_factory=list)


class Acquirer:
    def __init__(self, cal: Calibration, mean_dt: float = 1.0, info: WeldInfo | None = None):
        self.cal = cal
        self.mean_dt = mean_dt
        self.info = info or WeldInfo()
        self.trigger = Trigger()
        self.single_shot = False
        self.cap = MAX_SECONDS * FS
        self.buf = np.zeros((len(CHANNELS), self.cap), np.float32)
        self.total = 0                       # quadros recebidos desde o início
        self.means: dict[int, dict[str, list]] = {1: {}, 2: {}}
        self._qm_total = {1: 0.0, 2: 0.0}
        self._pending = np.zeros((len(CHANNELS), 0), np.float32)
        self.lock = threading.Lock()
        self.status = Status()
        self.src: Source | None = None
        self._th = None
        self._stop = threading.Event()
        self._carry = np.zeros(0, np.int16)
        self._aligned = False
        self._raw_file = None
        self._raw_lock = threading.Lock()
        self._lost_seen = 0
        self._blocks = 0
        self._rate_t0 = None
        self._rate_n0 = 0
        self.raw_cap = RAW_SECONDS * FS      # quadros brutos alinhados (calibração)
        self._raw = np.zeros((self.raw_cap, WORDS_PER_FRAME), np.int16)
        self._raw_total = 0

    # ------------------------------------------------------------------ controle
    def start(self, src: Source):
        self.stop()
        with self.lock:
            self.total = 0
            self.means = {1: {}, 2: {}}
            self._qm_total = {1: 0.0, 2: 0.0}
            self._pending = np.zeros((len(CHANNELS), 0), np.float32)
            self._carry = np.zeros(0, np.int16)
            self._aligned = False
            self._raw_total = 0
            self.status = Status(running=True, source=src.description)
            self._lost_seen, self._blocks = 0, 0
        self.src = src
        self._stop.clear()
        src.start()
        self.status.source = src.description
        self._th = threading.Thread(target=self._worker, daemon=True)
        self._th.start()

    def stop(self):
        self._stop.set()
        if self._th:
            self._th.join(timeout=2)
            self._th = None
        if self.src:
            try:
                self.src.stop()
            finally:
                self.src = None
        self.status.running = False
        self.record_raw(None)

    def record_raw(self, path: str | None):
        """Grava o fluxo bruto (int16) para diagnóstico — essencial na validação em campo."""
        with self._raw_lock:
            if self._raw_file:
                self._raw_file.close()
                self._raw_file = None
            if path:
                self._raw_file = open(path, "wb")

    # ------------------------------------------------------------------ thread
    def _worker(self):
        try:
            while not self._stop.is_set():
                try:
                    w = self.src.q.get(timeout=0.2)
                except queue.Empty:
                    continue
                with self._raw_lock:
                    if self._raw_file:
                        self._raw_file.write(np.asarray(w, np.int16).tobytes())
                # descarte na fila ou overflow do driver desalinha os quadros: realinhar
                lost = self.src.dropped + self.src.overflows
                if lost != self._lost_seen:
                    self._lost_seen = lost
                    self._realign("perda de dados detectada")
                self._blocks += 1
                if self._aligned:            # verificação contínua: custo ~0,1 ms por bloco
                    self._check_alignment(w)
                self._feed(np.asarray(w, np.int16))
        except Exception as e:  # nunca morrer em silêncio
            self.status.messages.append(f"ERRO na aquisição: {e!r}")
            self.status.running = False

    def _realign(self, why: str):
        self._aligned = False
        self._carry = np.zeros(0, np.int16)
        self.status.messages.append(f"Realinhando quadros ({why}).")

    def _check_alignment(self, w):
        w = np.concatenate((self._carry, np.asarray(w, np.int16)))
        if len(w) >= 800:
            off, conf = find_alignment(w, self.cal)
            if off != 0 and conf > 0.5:
                self._realign(f"deslocamento {off} detectado")

    def _feed(self, w: np.ndarray):
        w = np.concatenate((self._carry, w))
        if not self._aligned:
            if len(w) < 4000:
                self._carry = w
                return
            off, conf = find_alignment(w, self.cal)
            self.status.align_offset, self.status.align_conf = off, conf
            w = w[off:]
            self._aligned = True
        n = len(w) // WORDS_PER_FRAME
        self._carry = w[n * WORDS_PER_FRAME:]
        if n == 0:
            return
        self._store_raw(w[: n * WORDS_PER_FRAME])
        d = decode(w[: n * WORDS_PER_FRAME], self.cal)
        block = np.vstack([d[c] for c in CHANNELS])
        self.status.battery_v = battery_voltage(d["_ubat_raw"], self.cal)
        self._store(block)
        now = time.perf_counter()
        if self._rate_t0 is None:
            self._rate_t0, self._rate_n0 = now, self.total
        elif now - self._rate_t0 >= 2.0:
            self.status.frames_per_s = (self.total - self._rate_n0) / (now - self._rate_t0)
            self._rate_t0, self._rate_n0 = now, self.total
        if self.src:
            self.status.dropped_words = self.src.dropped
            self.status.overflows = self.src.overflows

    def _store_raw(self, w: np.ndarray):
        q = np.asarray(w, np.int16).reshape(-1, WORDS_PER_FRAME)[-self.raw_cap:]
        n = len(q)
        with self.lock:
            start = self._raw_total % self.raw_cap
            first = min(n, self.raw_cap - start)
            self._raw[start:start + first] = q[:first]
            if first < n:
                self._raw[: n - first] = q[first:]
            self._raw_total += n

    def raw_latest(self, seconds: float) -> np.ndarray:
        """Últimos quadros brutos alinhados (n × 8 int16), para a calibração."""
        with self.lock:
            n = min(int(seconds * FS), self.raw_cap, self._raw_total)
            if n <= 0:
                return np.zeros((0, WORDS_PER_FRAME), np.int16)
            end = self._raw_total % self.raw_cap
            idx = (np.arange(end - n, end)) % self.raw_cap
            return self._raw[idx].copy()

    def _store(self, block: np.ndarray):
        n = block.shape[1]
        with self.lock:
            start = self.total % self.cap
            first = min(n, self.cap - start)
            self.buf[:, start:start + first] = block[:, :first]
            if first < n:
                self.buf[:, : n - first] = block[:, first:]
            prev_total = self.total
            self.total += n
            self.status.t = self.total / FS
            self._update_means(block)
        self._check_trigger(block, prev_total)
        if self.single_shot and self.total >= self.cap:
            threading.Thread(target=self.stop, daemon=True).start()

    def _update_means(self, block: np.ndarray):
        self._pending = np.concatenate((self._pending, block), axis=1)
        k = int(round(self.mean_dt * FS))
        m = self._pending.shape[1] // k
        if m == 0:
            return
        chunk, self._pending = self._pending[:, : m * k], self._pending[:, m * k:]
        sig = dict(zip(CHANNELS, chunk))
        for src in (1, 2):
            st = window_stats(sig, src, self.mean_dt, self.cal["IarcoMin"], self.info)
            acc = self.means[src]
            self._qm_total[src] += float(np.sum(st["Qm"]))
            for key, v in st.items():
                if key in ("t", "QmA", "QzA", "TA", "TG"):
                    continue
                acc.setdefault(key, []).extend(v.tolist())

    def _check_trigger(self, block, prev_total):
        tg = self.trigger
        if not tg.enabled or self.status.triggered_at is not None:
            return
        x = block[CHANNELS.index(tg.channel)]
        hit = np.flatnonzero(x > tg.level if tg.above else x < tg.level)
        if len(hit):
            ev = prev_total + int(hit[0])
            self.status.triggered_at = ev / FS
            post = int((1 - tg.position) * tg.window_s * FS)

            def finish():
                while self.total < ev + post and not self._stop.is_set():
                    time.sleep(0.02)
                self.stop()
            threading.Thread(target=finish, daemon=True).start()

    # ------------------------------------------------------------------ leitura
    def available(self) -> tuple[float, float]:
        """Intervalo de tempo (s) disponível no buffer instantâneo."""
        with self.lock:
            t1 = self.total / FS
            return max(0.0, t1 - MAX_SECONDS), t1

    def window(self, t0: float, t1: float) -> dict[str, np.ndarray]:
        with self.lock:
            a, b = self.available_nolock()
            i0 = int(round(max(t0, a) * FS))
            i1 = int(round(min(t1, b) * FS))
            if i1 <= i0:
                return {c: np.zeros(0, np.float32) for c in CHANNELS} | {"t": np.zeros(0)}
            idx = np.arange(i0, i1) % self.cap
            out = {c: self.buf[k, idx].copy() for k, c in enumerate(CHANNELS)}
        out["t"] = np.arange(i0, i1) / FS
        return out

    def available_nolock(self):
        t1 = self.total / FS
        return max(0.0, t1 - MAX_SECONDS), t1

    def latest(self, seconds: float) -> dict[str, np.ndarray]:
        _, t1 = self.available()
        return self.window(t1 - seconds, t1)

    def wire_total(self, src: int) -> float:
        """Arame acumulado (m) sem converter a série inteira (chamado a cada 100 ms)."""
        with self.lock:
            return self._qm_total[src]

    def mean_series(self, src: int) -> dict[str, np.ndarray]:
        with self.lock:
            m = {k: np.asarray(v) for k, v in self.means[src].items()}
        if not m:
            return {}
        n = len(m["Um"])
        m["t"] = np.arange(n) * self.mean_dt
        m["QmA"] = np.cumsum(m["Qm"])
        m["QzA"] = np.cumsum(m["Vz"] * self.mean_dt / 60.0)
        return m

    def load_means(self, means: dict[int, dict[str, np.ndarray]], dt: float):
        """Carrega médias de um .aqm (modo análise)."""
        self.stop()
        with self.lock:
            self.mean_dt = dt
            self.means = {1: {}, 2: {}}
            for src, m in means.items():
                acc = {k: list(np.asarray(v, float)) for k, v in m.items()}
                acc["TC"] = list(np.asarray(m["Va"]) * 60.0 * self.info.wire_density_gm / 1000.0)
                self.means[src] = acc
                self._qm_total[src] = float(np.sum(m["Qm"]))
        self.status = Status(source="arquivo de médias")

    def load_signals(self, sig: dict[str, np.ndarray]):
        """Carrega sinais de arquivo no buffer (modo análise, sem hardware)."""
        self.stop()
        n = min(len(sig["U1"]), self.cap)
        with self.lock:
            self.total = 0
            self.means = {1: {}, 2: {}}
            self._qm_total = {1: 0.0, 2: 0.0}
            self._pending = np.zeros((len(CHANNELS), 0), np.float32)
        block = np.vstack([np.asarray(sig[c][:n], np.float32) for c in CHANNELS])
        self._store(block)
        self.status = Status(source="arquivo")
