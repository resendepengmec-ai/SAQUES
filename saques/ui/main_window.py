"""Interface principal do SAQUES (PySide6 + pyqtgraph)."""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import FS, __version__
from ..acquire import Acquirer, MAX_SECONDS
from ..analysis import WeldInfo, beads, transfer_histograms
from ..calibration import Calibration
from ..device import SimSource, list_input_devices, open_best, AudioSource
from ..files import (INFO_ROWS, export_csv, export_inst_txt, header_info, make_header, read_aqi,
                     read_aqm, write_aqi, write_aqm)
from ..protocol import CHANNELS
from ..transferencia import NOMES as MODO_NOME, Parametros as ParTransf, classificar_ensaio
from .aba_calibracao import AbaCalibracao
from .aba_transferencia import NAO_CLASSIFICAR, AbaTransferencia

# Paleta (dataviz, modo escuro validado): cor = identidade da FONTE, nunca da grandeza.
SURFACE = "#191919"
GRID = "#3a3a3a"
TEXT = "#efefef"
TEXT2 = "#9c9c9c"
SRC_COLOR = {1: "#338ced", 2: "#e76624"}
QUANT = [("U", "Tensão", "V"), ("I", "Corrente", "A"), ("Va", "Vel. arame", "m/min"), ("Vz", "Vazão de gás", "l/min")]
TIMEBASES = ["0.02", "0.05", "0.1", "0.2", "0.5", "1", "2", "5", "10", "20", "60"]

pg.setConfigOptions(background=SURFACE, foreground=TEXT2, antialias=False)

QSS = f"""
QWidget {{ background:#202020; color:{TEXT}; font-size:10pt; }}
QTabWidget::pane {{ border:1px solid #333; }}
QTabBar::tab {{ background:#262626; padding:7px 14px; border:1px solid #333; border-bottom:none; }}
QTabBar::tab:selected {{ background:{SURFACE}; color:#fff; border-top:2px solid {SRC_COLOR[1]}; }}
QPushButton {{ background:#2d2d2d; border:1px solid #444; padding:6px 12px; border-radius:4px; }}
QPushButton:hover {{ background:#383838; }}
QPushButton#start {{ background:#0a6b1c; border-color:#0aac23; font-weight:bold; }}
QPushButton#stop {{ background:#7a2323; border-color:#eb6263; font-weight:bold; }}
QPushButton:disabled {{ color:#666; background:#262626; }}
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {{ background:#151515; border:1px solid #444; padding:3px; border-radius:3px; }}
QHeaderView::section {{ background:#2a2a2a; padding:4px; border:none; border-right:1px solid #333; }}
QTableWidget {{ gridline-color:#333; background:{SURFACE}; alternate-background-color:#1f1f1f; }}
QGroupBox {{ border:1px solid #333; margin-top:14px; padding-top:6px; border-radius:4px; }}
QGroupBox::title {{ subcontrol-origin: margin; left:8px; color:{TEXT2}; }}
QStatusBar {{ background:#151515; color:{TEXT2}; }}
"""


def load_fonts(assets: Path) -> str:
    fam = "Consolas"
    for f in (assets / "fonts").glob("*.[tT][tT][fF]"):
        i = QtGui.QFontDatabase.addApplicationFont(str(f))
        fams = QtGui.QFontDatabase.applicationFontFamilies(i)
        if fams and fams[0] == "Digital Readout Upright":
            fam = fams[0]
    return fam


class StackedPlots(QtWidgets.QWidget):
    """Pequenos múltiplos com eixo X compartilhado (um eixo Y por grandeza)."""

    def __init__(self, xlabel="t (s)", parent=None, markers=False):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.glw = pg.GraphicsLayoutWidget()
        lay.addWidget(self.glw)
        self.plots, self.curves = {}, {}
        first = None
        for k, (q, name, un) in enumerate(QUANT):
            p = self.glw.addPlot(row=k, col=0)
            p.showGrid(x=True, y=True, alpha=0.25)
            p.setLabel("left", f"{name} ({un})", color=TEXT2)
            p.getAxis("left").enableAutoSIPrefix(False)
            p.getAxis("bottom").enableAutoSIPrefix(False)
            p.setClipToView(True)
            p.setDownsampling(auto=True, mode="peak")
            if first is None:
                first = p
                leg = p.addLegend(offset=(-10, 5), labelTextColor=TEXT)
            else:
                p.setXLink(first)
            if k == len(QUANT) - 1:
                p.setLabel("bottom", xlabel, color=TEXT2)
            for s in (1, 2):
                kw = dict(symbol="o", symbolSize=5, symbolPen=None, symbolBrush=SRC_COLOR[s]) if markers else {}
                c = p.plot(pen=pg.mkPen(SRC_COLOR[s], width=2), name=f"Fonte {s}" if k == 0 else None, **kw)
                self.curves[(q, s)] = c
            self.plots[q] = p

    def set_data(self, t, data, prefix=""):
        for (q, s), c in self.curves.items():
            y = data.get(f"{prefix}{q}{s}")
            if y is None or len(y) == 0:
                c.setData([], [])
            else:
                c.setData(t, y)
        for q, p in self.plots.items():  # canal ocioso: faixa mínima, sem escala "x0.001"
            ys = [data.get(f"{prefix}{q}{s}") for s in (1, 2)]
            ys = [y for y in ys if y is not None and len(y)]
            if ys and max(float(np.ptp(y)) for y in ys) < 1e-6 and max(float(np.max(np.abs(y))) for y in ys) < 1e-6:
                p.enableAutoRange(y=False)
                p.setYRange(0, 1)
            else:
                p.enableAutoRange(y=True)

    def show_source(self, s, visible):
        for (q, ss), c in self.curves.items():
            if ss == s:
                c.setVisible(visible)


class DigitalPanel(QtWidgets.QFrame):
    def __init__(self, family, parent=None):
        super().__init__(parent)
        self.setStyleSheet("QFrame{background:#0f0f0f;border-top:1px solid #333;} QLabel{background:transparent;}")
        g = QtWidgets.QGridLayout(self)
        g.setContentsMargins(10, 6, 10, 6)
        self.vals = {}
        items = [("U", "V", "%.1f"), ("I", "A", "%.0f"), ("Va", "m/min", "%.1f"), ("Vz", "l/min", "%.1f"),
                 ("P", "kW", "%.2f"), ("Qm", "m", "%.2f")]
        for r, s in enumerate((1, 2)):
            tag = QtWidgets.QLabel(f"FONTE {s}")
            tag.setStyleSheet(f"color:{SRC_COLOR[s]};font-weight:bold;")
            g.addWidget(tag, r, 0)
            for c, (q, un, fmt) in enumerate(items):
                cap = QtWidgets.QLabel(f"{q}{s}")
                cap.setStyleSheet(f"color:{TEXT2};font-size:9pt;")
                v = QtWidgets.QLabel("--")
                v.setStyleSheet(f"color:#9ff0b0;font-family:'{family}';font-size:22pt;")
                v.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                v.setMinimumWidth(110)
                u = QtWidgets.QLabel(un)
                u.setStyleSheet(f"color:{TEXT2};font-size:9pt;")
                box = QtWidgets.QHBoxLayout()
                box.addWidget(cap)
                box.addWidget(v)
                box.addWidget(u)
                g.addLayout(box, r, 1 + c)
                self.vals[f"{q}{s}"] = (v, fmt)
        self.extra = {}
        for r, (k, un) in enumerate((("Tempo", "s"), ("Bateria", "V"))):
            cap = QtWidgets.QLabel(k)
            cap.setStyleSheet(f"color:{TEXT2};font-size:9pt;")
            v = QtWidgets.QLabel("--")
            v.setStyleSheet(f"color:#ffd27a;font-family:'{family}';font-size:18pt;")
            g.addWidget(cap, r, 8)
            g.addWidget(v, r, 9)
            g.addWidget(QtWidgets.QLabel(un), r, 10)
            self.extra[k] = v

    def update_values(self, d: dict):
        for k, (lab, fmt) in self.vals.items():
            v = d.get(k)
            lab.setText("--" if v is None or not np.isfinite(v) else fmt % v)
        for k, lab in self.extra.items():
            v = d.get(k)
            lab.setText("--" if v is None or not np.isfinite(v) else f"{v:.1f}")


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, base_dir: Path, assets: Path, cnf_path: Path | None = None):
        super().__init__()
        self.base_dir = base_dir
        self.cnf_path = Path(cnf_path) if cnf_path else base_dir / "SAPV4.CNF"
        self.setWindowTitle(f"SAQUES — Sistema de Aquisição de Energia de Soldagem  ({__version__})")
        self.resize(1440, 900)
        self.setStyleSheet(QSS)
        self.font_family = load_fonts(assets)
        cnf = self.cnf_path
        self.cal = Calibration.load(cnf) if cnf.exists() else Calibration()
        self.info = WeldInfo()
        self.acq = Acquirer(self.cal, info=self.info)
        self.file_header = None
        self.live = False
        self._build()
        self.timer = QtCore.QTimer(self, interval=100, timeout=self._tick)
        self.timer.start()
        self._log(f"Calibração: {self.cal.source}")
        if not cnf.exists():
            self._log("AVISO: SAPV4.CNF não encontrado — use o arquivo do seu equipamento (Diagnóstico ▸ Carregar CNF).")

    # ------------------------------------------------------------------ montagem
    def _build(self):
        central = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(central)
        v.setContentsMargins(6, 6, 6, 0)
        v.addLayout(self._toolbar())
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self._tab_inst(), "Gráficos Instantâneos")
        self.tabs.addTab(self._tab_means(), "G. Médias/Eficazes")
        self.tabs.addTab(self._tab_table(), "Tabela")
        self.tabs.addTab(self._tab_hist(), "Histogramas")
        self.tabs.addTab(self._tab_ui(), "Gráfico U×I")
        self.tabs.addTab(self._tab_info(), "Informações")
        self.tabs.addTab(self._tab_diag(), "Dispositivo / Diagnóstico")
        self.aba_tr = AbaTransferencia(self.acq, self.base_dir)   # no fim: os índices fixos acima não mudam
        self.tabs.addTab(self.aba_tr, "Transferência")
        self.aba_cal = AbaCalibracao(self)
        self.tabs.addTab(self.aba_cal, "Calibração")
        v.addWidget(self.tabs, 1)
        self.panel = DigitalPanel(self.font_family)
        v.addWidget(self.panel)
        self.setCentralWidget(central)
        self.status = self.statusBar()
        self.conn = QtWidgets.QLabel("● Desconectado")
        self.conn.setStyleSheet("color:#eb6263;font-weight:bold;padding:0 8px;")
        self.tr_status = QtWidgets.QLabel("")
        self.tr_status.setStyleSheet(f"color:{TEXT};padding:0 8px;")
        self.status.addPermanentWidget(self.tr_status)
        self.status.addPermanentWidget(self.conn)

    def _toolbar(self):
        h = QtWidgets.QHBoxLayout()
        self.btn_start = QtWidgets.QPushButton("▶  Iniciar", objectName="start", clicked=self.start_acq)
        self.btn_stop = QtWidgets.QPushButton("■  Finalizar", objectName="stop", clicked=self.stop_acq, enabled=False)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItems(["Aquisição contínua", "Aquisição única (600 s)", "Aquisição com trigger"])
        self.src_sel = QtWidgets.QComboBox()
        self.src_sel.addItems(["Hardware SAQUES (USB)", "Simulador (arquivo .aqi)"])
        h.addWidget(self.btn_start)
        h.addWidget(self.btn_stop)
        h.addWidget(self.mode)
        self.btn_trig = QtWidgets.QPushButton("Trigger…", clicked=self.config_trigger)
        h.addWidget(self.btn_trig)
        h.addWidget(QtWidgets.QLabel("Fonte de dados:"))
        h.addWidget(self.src_sel)
        h.addStretch(1)
        for txt, fn in (("Abrir…", self.open_file), ("Salvar .aqi", self.save_file),
                        ("Salvar .aqm", self.save_means), ("Exportar TXT", self.export_txt)):
            h.addWidget(QtWidgets.QPushButton(txt, clicked=fn))
        return h

    def _time_controls(self, on_load, default_tb="1"):
        h = QtWidgets.QHBoxLayout()
        tb = QtWidgets.QComboBox()
        tb.addItems(TIMEBASES)
        tb.setCurrentText(default_tb)
        t0 = QtWidgets.QDoubleSpinBox(decimals=3, maximum=1e6, singleStep=0.25)
        h.addWidget(QtWidgets.QLabel("Base de tempo (s):"))
        h.addWidget(tb)
        h.addWidget(QtWidgets.QLabel("T. inicial (s):"))
        h.addWidget(t0)
        back = QtWidgets.QPushButton("◀")
        fwd = QtWidgets.QPushButton("▶")
        h.addWidget(back)
        h.addWidget(fwd)
        h.addWidget(QtWidgets.QPushButton("Carregar", clicked=on_load))
        back.clicked.connect(lambda: (t0.setValue(max(0, t0.value() - float(tb.currentText()) / 4)), on_load()))
        fwd.clicked.connect(lambda: (t0.setValue(t0.value() + float(tb.currentText()) / 4), on_load()))
        self.avail_lbl = getattr(self, "avail_lbl", None)
        h.addStretch(1)
        chk = []
        for s in (1, 2):
            c = QtWidgets.QCheckBox(f"Fonte {s}", checked=True)
            c.setStyleSheet(f"color:{SRC_COLOR[s]};")
            h.addWidget(c)
            chk.append(c)
        return h, tb, t0, chk

    def _tab_inst(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        h, self.inst_tb, self.inst_t0, chk = self._time_controls(self.load_inst, "0.2")
        self.inst_avail = QtWidgets.QLabel("")
        self.inst_avail.setStyleSheet(f"color:{TEXT2};")
        h.insertWidget(0, self.inst_avail)
        v.addLayout(h)
        self.inst = StackedPlots()
        for s, c in zip((1, 2), chk):
            c.toggled.connect(lambda on, s=s: self.inst.show_source(s, on))
        v.addWidget(self.inst, 1)
        return w

    def _tab_means(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        h = QtWidgets.QHBoxLayout()
        self.mean_kind = QtWidgets.QComboBox()
        self.mean_kind.addItems(["Médios", "Eficazes"])
        self.mean_dt = QtWidgets.QComboBox()
        self.mean_dt.addItems(["1 s", "0,1 s"])
        self.mean_dt.currentIndexChanged.connect(
            lambda i: setattr(self.acq, "mean_dt", 1.0 if i == 0 else 0.1))
        h.addWidget(QtWidgets.QLabel("Valores:"))
        h.addWidget(self.mean_kind)
        h.addWidget(QtWidgets.QLabel("Amostra:"))
        h.addWidget(self.mean_dt)
        h.addWidget(QtWidgets.QLabel("(a alteração vale na próxima aquisição)"))
        h.addStretch(1)
        v.addLayout(h)
        self.means = StackedPlots("t (s)", markers=True)
        v.addWidget(self.means, 1)
        return w

    def _tab_table(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        h = QtWidgets.QHBoxLayout()
        self.tab_src = QtWidgets.QComboBox()
        self.tab_src.addItems(["Fonte 1", "Fonte 2"])
        self.tab_kind = QtWidgets.QComboBox()
        self.tab_kind.addItems(["Ponto", "Cordão", "Ambos"])
        h.addWidget(QtWidgets.QLabel("Fonte:"))
        h.addWidget(self.tab_src)
        h.addWidget(QtWidgets.QLabel("Tipo tabela:"))
        h.addWidget(self.tab_kind)
        h.addWidget(QtWidgets.QPushButton("Confirmar", clicked=self.load_table))
        h.addWidget(QtWidgets.QPushButton("Exportar CSV", clicked=self.export_table))
        h.addStretch(1)
        v.addLayout(h)
        self.table = QtWidgets.QTableWidget(alternatingRowColors=True)
        self.table.verticalHeader().setVisible(False)
        v.addWidget(self.table, 1)
        self.table_tot = QtWidgets.QLabel("")
        self.table_tot.setStyleSheet(f"color:{TEXT2};padding:4px;")
        v.addWidget(self.table_tot)
        return w

    def _tab_hist(self):
        w = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(w)
        ctl = QtWidgets.QHBoxLayout()
        self.h_t0 = QtWidgets.QDoubleSpinBox(decimals=2, maximum=1e6)
        self.h_t1 = QtWidgets.QDoubleSpinBox(decimals=2, maximum=1e6, value=5)
        self.h_src = QtWidgets.QComboBox()
        self.h_src.addItems(["Fonte 1", "Fonte 2"])
        self.h_use = QtWidgets.QCheckBox("Usar limiares")
        self.h_ut = QtWidgets.QDoubleSpinBox(decimals=1, maximum=200, value=20)
        self.h_it = QtWidgets.QDoubleSpinBox(decimals=0, maximum=1000, value=150)
        self.h_kind = QtWidgets.QComboBox()
        self.h_kind.addItems(["Período de transferência (T)", "Período de arco (Ta)", "Período de curto (Tc)",
                              "Picos de corrente (Ip)", "Picos de tensão (Up)", "Derivada de subida (Ds)",
                              "Derivada de descida (Dd)"])
        for wd in (QtWidgets.QLabel("Fonte:"), self.h_src, QtWidgets.QLabel("T. inicial"), self.h_t0,
                   QtWidgets.QLabel("T. final"), self.h_t1, self.h_use, QtWidgets.QLabel("U lim. (V)"), self.h_ut,
                   QtWidgets.QLabel("I lim. (A)"), self.h_it, self.h_kind,
                   QtWidgets.QPushButton("Calcular", clicked=self.load_hist)):
            ctl.addWidget(wd)
        ctl.addStretch(1)
        g.addLayout(ctl, 0, 0, 1, 2)
        self.hist_plot = pg.PlotWidget()
        self.hist_plot.showGrid(y=True, alpha=0.25)
        self.hist_plot.setLabel("left", "Nº de eventos")
        g.addWidget(self.hist_plot, 1, 0)
        self.hist_info = QtWidgets.QTableWidget(alternatingRowColors=True)
        self.hist_info.setColumnCount(5)
        self.hist_info.setHorizontalHeaderLabels(["Grandeza", "Total", "Média", "D.P.", "D.R. (%)"])
        self.hist_info.verticalHeader().setVisible(False)
        self.hist_info.setMinimumWidth(470)
        self.hist_gen = QtWidgets.QLabel("")
        self.hist_gen.setStyleSheet(f"color:{TEXT};padding:6px;")
        self.hist_gen.setWordWrap(True)
        side = QtWidgets.QVBoxLayout()
        side.addWidget(QtWidgets.QLabel("Informações dos histogramas"))
        side.addWidget(self.hist_info, 1)
        side.addWidget(self.hist_gen)
        g.addLayout(side, 1, 1)
        g.setColumnStretch(0, 3)
        g.setColumnStretch(1, 2)
        self._hist_cache = None
        self.h_kind.currentIndexChanged.connect(self._draw_hist)
        return w

    def _tab_ui(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        h = QtWidgets.QHBoxLayout()
        self.ui_t0 = QtWidgets.QDoubleSpinBox(decimals=2, maximum=1e6)
        self.ui_len = QtWidgets.QDoubleSpinBox(decimals=2, maximum=60, value=1.0)
        for wd in (QtWidgets.QLabel("T. inicial (s)"), self.ui_t0, QtWidgets.QLabel("Duração (s)"), self.ui_len,
                   QtWidgets.QPushButton("Carregar", clicked=self.load_ui)):
            h.addWidget(wd)
        h.addStretch(1)
        v.addLayout(h)
        self.ui_plot = pg.PlotWidget()
        self.ui_plot.showGrid(x=True, y=True, alpha=0.25)
        self.ui_plot.setLabel("bottom", "Corrente (A)")
        self.ui_plot.setLabel("left", "Tensão (V)")
        self.ui_plot.addLegend(labelTextColor=TEXT)
        self.ui_sc = {s: self.ui_plot.plot(pen=None, symbol="o", symbolSize=3, symbolPen=None,
                                           symbolBrush=pg.mkBrush(SRC_COLOR[s] + "66"), name=f"Fonte {s}")
                      for s in (1, 2)}
        v.addWidget(self.ui_plot, 1)
        return w

    def _tab_info(self):
        w = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(w)
        self.info_fields = {}
        rows = ["Processo", "Vel. arame de ref. (m/min)", "Material do arame", "Diâmetro do arame (mm)",
                "Densidade do arame (g/m)", "Preço do arame (R$/kg)", "Tipo de gás", "Vazão de ref. (l/min)",
                "Preço do gás (R$/m³)"]
        defaults = ["MIG/MAG", "5,0", "ER70S-6", "1,2", "8,88", "0", "C25", "12", "0"]
        for s in (1, 2):
            box = QtWidgets.QGroupBox(f"Informações gerais — Fonte {s}")
            f = QtWidgets.QFormLayout(box)
            for r, d in zip(rows, defaults):
                e = QtWidgets.QLineEdit(d)
                f.addRow(r, e)
                self.info_fields[(s, r)] = e
            g.addWidget(box, 0, s - 1)
        add = QtWidgets.QGroupBox("Informações adicionais")
        av = QtWidgets.QVBoxLayout(add)
        self.notes = QtWidgets.QPlainTextEdit()
        self.notes.setPlaceholderText("Anotações do ensaio (operador, corpo de prova, EPS, etc.)")
        av.addWidget(self.notes)
        g.addWidget(add, 1, 0, 1, 2)
        g.addWidget(QtWidgets.QPushButton("Validar", clicked=self.validate_info), 2, 1,
                    alignment=QtCore.Qt.AlignRight)
        return w

    def _tab_diag(self):
        w = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(w)
        box = QtWidgets.QGroupBox("Dispositivos de entrada detectados")
        bv = QtWidgets.QVBoxLayout(box)
        self.dev_list = QtWidgets.QListWidget()
        bv.addWidget(self.dev_list)
        hb = QtWidgets.QHBoxLayout()
        hb.addWidget(QtWidgets.QPushButton("Atualizar lista", clicked=self.refresh_devices))
        hb.addWidget(QtWidgets.QPushButton("Usar selecionado", clicked=self.use_selected_device))
        hb.addWidget(QtWidgets.QPushButton("Carregar SAPV4.CNF…", clicked=self.load_cnf))
        bv.addLayout(hb)
        g.addWidget(box, 0, 0)
        st = QtWidgets.QGroupBox("Saúde do fluxo")
        f = QtWidgets.QFormLayout(st)
        self.diag = {}
        for k in ("Modo de abertura", "Taxa de quadros medida (esperado 5000/s)", "Alinhamento de quadro",
                  "Bateria", "Palavras descartadas", "Sobrecargas do driver"):
            lab = QtWidgets.QLabel("--")
            f.addRow(k, lab)
            self.diag[k] = lab
        self.btn_raw = QtWidgets.QPushButton("Gravar fluxo bruto (.saqraw)", checkable=True, toggled=self.toggle_raw)
        f.addRow(self.btn_raw)
        g.addWidget(st, 0, 1)
        lg = QtWidgets.QGroupBox("Registro")
        lv = QtWidgets.QVBoxLayout(lg)
        self.log = QtWidgets.QPlainTextEdit(readOnly=True)
        self.log.setStyleSheet("font-family:Consolas,monospace;font-size:9pt;")
        lv.addWidget(self.log)
        g.addWidget(lg, 1, 0, 1, 2)
        self.refresh_devices()
        return w

    # ------------------------------------------------------------------ ações
    def _log(self, msg):
        self.log.appendPlainText(time.strftime("%H:%M:%S  ") + msg)

    def refresh_devices(self):
        self.dev_list.clear()
        self.devices = list_input_devices()
        for d in self.devices:
            it = QtWidgets.QListWidgetItem(("★ " if d.is_sap else "   ") + d.label())
            if d.is_sap:
                it.setForeground(QtGui.QColor("#9ff0b0"))
            self.dev_list.addItem(it)
        if not self.devices:
            self.dev_list.addItem("(nenhum dispositivo de entrada de áudio — PortAudio indisponível?)")

    def use_selected_device(self):
        r = self.dev_list.currentRow()
        if 0 <= r < len(self.devices):
            self._manual_dev = self.devices[r]
            self._log(f"Dispositivo escolhido manualmente: {self._manual_dev.label()}")

    def load_cnf(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "SAPV4.CNF", str(self.base_dir), "CNF (*.CNF *.cnf)")
        if p:
            self.usar_calibracao(Calibration.load(p))
            self._log(f"Calibração carregada: {p}")

    def usar_calibracao(self, cal: Calibration):
        self.cal = cal
        self.acq.cal = cal

    def config_trigger(self):
        tg = self.acq.trigger
        d = QtWidgets.QDialog(self)
        d.setWindowTitle("Configuração do trigger")
        f = QtWidgets.QFormLayout(d)
        ch = QtWidgets.QComboBox()
        ch.addItems(["U1", "I1", "U2", "I2"])
        ch.setCurrentText(tg.channel)
        cond = QtWidgets.QComboBox()
        cond.addItems(["Maior que", "Menor que"])
        cond.setCurrentIndex(0 if tg.above else 1)
        lvl = QtWidgets.QDoubleSpinBox(decimals=1, minimum=-600, maximum=600, value=tg.level)
        pos = QtWidgets.QComboBox()
        pos.addItems(["1/4", "1/2", "3/4"])
        pos.setCurrentText({0.25: "1/4", 0.5: "1/2", 0.75: "3/4"}.get(tg.position, "1/2"))
        win = QtWidgets.QDoubleSpinBox(decimals=2, minimum=0.02, maximum=60, value=tg.window_s)
        for lab, wd in (("Variável", ch), ("Condição", cond), ("Valor", lvl), ("Posição na tela", pos),
                        ("Janela (s)", win)):
            f.addRow(lab, wd)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec():
            tg.channel, tg.above, tg.level = ch.currentText(), cond.currentIndex() == 0, lvl.value()
            tg.position = {"1/4": 0.25, "1/2": 0.5, "3/4": 0.75}[pos.currentText()]
            tg.window_s = win.value()
            self.mode.setCurrentIndex(2)
            self._log(f"Trigger: {tg.channel} {'>' if tg.above else '<'} {tg.level} , posição {pos.currentText()}")

    def toggle_raw(self, on):
        if on:
            p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Fluxo bruto", str(self.base_dir / "captura.saqraw"),
                                                         "Fluxo bruto (*.saqraw)")
            if not p:
                self.btn_raw.setChecked(False)
                return
            self.acq.record_raw(p)
            self._log(f"Gravando fluxo bruto em {p}")
        else:
            self.acq.record_raw(None)

    def start_acq(self):
        self.validate_info()
        self.aba_tr.zerar_vivo()
        self.tr_status.setText("")
        self.acq.single_shot = self.mode.currentIndex() == 1
        self.acq.trigger.enabled = self.mode.currentIndex() == 2
        if self.src_sel.currentIndex() == 1:
            p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Arquivo para simular", str(self.base_dir), "SAQUES (*.aqi)")
            if not p:
                return
            sig, _ = read_aqi(p)
            src = SimSource(sig, self.cal)
            self._log(f"Simulador: {Path(p).name}")
        else:
            manual = getattr(self, "_manual_dev", None)
            if manual:
                src = AudioSource(manual, exclusive=manual.hostapi == "Windows WASAPI")
                try:
                    src.start()
                    src.stop()
                except Exception as e:
                    self._log(f"Falha ao abrir {manual.label()}: {e}")
                    return
            else:
                src, log = open_best(self.devices)
                for line in log:
                    self._log(line)
                if src is None:
                    QtWidgets.QMessageBox.warning(self, "SAQUES não encontrado",
                        "O hardware SAQUES não foi encontrado ou não pôde ser aberto.\n\n"
                        "Verifique: cabo USB, Gerenciador de Dispositivos (Áudio), "
                        "Privacidade ▸ Microfone ▸ permitir apps da área de trabalho.\n"
                        "Detalhes na aba Dispositivo / Diagnóstico.")
                    self.tabs.setCurrentIndex(6)
                    return
                src.stop()
        self.acq.start(src)
        self.live = True
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)

    def stop_acq(self):
        self.acq.stop()
        self.live = False
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        a, b = self.acq.available()
        self._log(f"Aquisição finalizada: {b - a:.1f} s disponíveis.")
        ev = self.acq.status.triggered_at
        if ev is not None:
            tg = self.acq.trigger
            self.inst_tb.setCurrentText(min(TIMEBASES, key=lambda x: abs(float(x) - tg.window_s)))
            self._log(f"Trigger disparou em t = {ev:.4f} s")
            a = max(a, ev - tg.position * float(self.inst_tb.currentText()))
        self.inst_t0.setValue(a)
        self.load_inst()

    def validate_info(self):
        def num(s, r, d):
            try:
                return float(self.info_fields[(s, r)].text().replace(",", "."))
            except ValueError:
                return d
        self.info.wire_diameter_mm = num(1, "Diâmetro do arame (mm)", 1.2)
        self.info.wire_density_gm = num(1, "Densidade do arame (g/m)", 8.88)
        self.info.wire_price_kg = num(1, "Preço do arame (R$/kg)", 0)
        self.info.gas_price_m3 = num(1, "Preço do gás (R$/m³)", 0)

    def open_file(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Abrir aquisição", str(self.base_dir),
                                                     "SAQUES (*.aqi *.aqm);;Instantâneos (*.aqi);;Médias (*.aqm)")
        if not p:
            return
        try:
            if p.lower().endswith(".aqm"):
                means, dt, info = read_aqm(p)
                self.acq.load_means(means, dt)
                self.mean_dt.setCurrentIndex(0 if dt >= 1 else 1)
                self._fill_info(info)
                self._log(f"Aberto {Path(p).name}: {len(means[1]['Um'])} amostras de {dt:g} s")
                self.tabs.setCurrentIndex(1)
                self._means_drawn = None
                return
            sig, hdr = read_aqi(p)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "Arquivo inválido", str(e))
            return
        self.open_signals(sig, hdr, p)

    def _fill_info(self, info):
        for s in (1, 2):
            for name, val in info.get(f"fonte{s}", {}).items():
                if (s, name) in self.info_fields and val:
                    self.info_fields[(s, name)].setText(val)
        self.notes.setPlainText("\n".join(t for t in info.get("obs", ()) if t))

    def _collect_info(self):
        obs = self.notes.toPlainText().replace("\n", " ")
        return {"obs": (obs, ""), **{f"fonte{s}": {name: (self.info_fields[(s, name)].text() if (s, name) in self.info_fields
                                                        else f"Fonte {s}") for name in INFO_ROWS} for s in (1, 2)}}

    def save_means(self):
        if not self.acq.mean_series(1):
            return
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Salvar médias", str(self.base_dir), "SAQUES médias (*.aqm)")
        if p:
            write_aqm(p, {s: self.acq.mean_series(s) for s in (1, 2)}, self.acq.mean_dt, self._collect_info())
            self._log(f"Salvo {p}")

    def open_signals(self, sig, hdr, name):
        self.file_header = hdr
        try:
            self._fill_info(header_info(hdr))
        except Exception:
            pass
        self.acq.load_signals(sig)
        n = len(sig["U1"])
        self._log(f"Aberto {Path(name).name}: {n} amostras ({n / FS:.2f} s)")
        self.setWindowTitle(f"SAQUES — {Path(name).name}")
        self.inst_t0.setValue(0)
        self.load_inst()
        self.h_t0.setValue(0)
        self.h_t1.setValue(min(n / FS, 5))
        self.aba_tr.t0.setValue(0)
        self.aba_tr.t1.setValue(n / FS)

    def save_file(self):
        a, b = self.acq.available()
        if b <= a:
            return
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Salvar aquisição", str(self.base_dir), "SAQUES (*.aqi)")
        if p:
            w = self.acq.window(a, b)
            write_aqi(p, w, make_header(self._collect_info()))
            self._log(f"Salvo {p}")

    def export_txt(self):
        a, b = self.acq.available()
        if b <= a:
            return
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Exportar texto", str(self.base_dir), "Texto (*.txt)")
        if p:
            export_inst_txt(p, self.acq.window(a, b))
            self._log(f"Exportado {p}")

    # ------------------------------------------------------------------ desenho
    def load_inst(self):
        tb = float(self.inst_tb.currentText())
        t0 = self.inst_t0.value()
        w = self.acq.window(t0, t0 + tb)
        self.inst.set_data(w["t"], w)

    def _means_data(self):
        kind = self.mean_kind.currentIndex()
        d, t = {}, None
        for s in (1, 2):
            m = self.acq.mean_series(s)
            if not m:
                continue
            t = m["t"]
            d[f"U{s}"] = m["Ue" if kind else "Um"]
            d[f"I{s}"] = m["Ie" if kind else "Im"]
            d[f"Va{s}"] = m["Va"]
            d[f"Vz{s}"] = m["Vz"]
        return t, d

    def load_table(self):
        s = self.tab_src.currentIndex() + 1
        m = self.acq.mean_series(s)
        if not m:
            self.table.setRowCount(0)
            return
        cols = [("t", "t (s)", "%.1f"), ("Im", f"Im{s} (A)", "%.1f"), ("Um", f"Um{s} (V)", "%.2f"),
                ("Qm", f"Qm{s} (m)", "%.3f"), ("TC", f"TC{s} (kg/h)", "%.2f"), ("tsa", f"tsa{s} (s)", "%.2f"),
                ("P", f"P{s} (kW)", "%.2f"), ("QmA", f"QmA{s} (m)", "%.3f"), ("QzA", f"QzA{s} (l)", "%.2f")]
        kind = self.tab_kind.currentIndex()
        bd = beads(m, self.cal["IarcoMin"])
        rows = []
        if kind == 0:
            rows = [[fmt % m[k][r] for k, _, fmt in cols] for r in range(min(len(m["t"]), 3600))]
            heads = [h for _, h, _ in cols]
        elif kind == 1:
            heads = ["Cordão", "t início (s)", "Im (A)", "Um (V)", "Ie (A)", "Ue (V)", "P (kW)", "tsa (s)", "Qm (m)", "E (kJ)"]
            rows = [[str(b["n"]), "%.1f" % b["t0"], "%.1f" % b["Im"], "%.2f" % b["Um"], "%.1f" % b["Ie"],
                     "%.2f" % b["Ue"], "%.2f" % b["P"], "%.1f" % b["tsa"], "%.3f" % b["Qm"], "%.1f" % b["E_kJ"]] for b in bd]
        else:
            heads = [h for _, h, _ in cols] + ["Cordão"]
            on = np.abs(m["Im"]) >= self.cal["IarcoMin"]
            for b in bd:
                i0 = int(round(b["t0"] / self.acq.mean_dt))
                for r in range(i0, i0 + b["amostras"]):
                    rows.append([fmt % m[k][r] for k, _, fmt in cols] + [str(b["n"])])
                rows.append(["Total", "%.1f" % b["Im"], "%.2f" % b["Um"], "%.3f" % b["Qm"], "", "%.1f" % b["tsa"],
                             "%.2f" % b["P"], "", "", str(b["n"])])
        self.table.clear()
        self.table.setColumnCount(len(heads))
        self.table.setHorizontalHeaderLabels(heads)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                it = QtWidgets.QTableWidgetItem(val.replace(".", ","))
                it.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                if row[0] == "Total":
                    it.setForeground(QtGui.QColor("#ffd27a"))
                self.table.setItem(r, c, it)
        self.table.resizeColumnsToContents()
        n = len(m["t"])
        self.table_tot.setText(
            f"Amostras: {n}   |   Cordões: {len(bd)}   |   Im média: {np.mean(m['Im']):.1f} A   |   "
            f"Tempo soldando: {np.sum(m['tsa']):.1f} s   |   Arame: {m['QmA'][-1]:.2f} m   |   Gás: {m['QzA'][-1]:.1f} l"
            .replace(".", ","))

    def export_table(self):
        s = self.tab_src.currentIndex() + 1
        m = self.acq.mean_series(s)
        if not m:
            return
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Exportar tabela", str(self.base_dir), "CSV (*.csv)")
        if p:
            export_csv(p, m, ["t", "Um", "Im", "Ue", "Ie", "Va", "Vz", "tsa", "P", "Qm", "TC", "QmA", "QzA"])

    def load_hist(self):
        s = self.h_src.currentIndex() + 1
        w = self.acq.window(self.h_t0.value(), self.h_t1.value())
        if len(w["t"]) < 10:
            return
        ut = self.h_ut.value() if self.h_use.isChecked() else None
        it = self.h_it.value() if self.h_use.isChecked() else None
        va = float(np.mean(w[f"Va{s}"])) or self._ref_va(s)
        self._hist_cache = transfer_histograms(w[f"U{s}"], w[f"I{s}"], ut, it, self.info.wire_diameter_mm, va)
        h = self._hist_cache
        keys = ["T", "Ta", "Tc", "Ip", "Up", "Ds", "Dd"]
        self.hist_info.setRowCount(len(keys))
        for r, k in enumerate(keys):
            hs = h[k]
            vals = [f"{hs.name} ({hs.unit})", str(hs.total), f"{hs.mean:.2f}", f"{hs.std:.2f}", f"{hs.rel:.1f}"]
            for c, v in enumerate(vals):
                self.hist_info.setItem(r, c, QtWidgets.QTableWidgetItem(v.replace(".", ",").replace("nan", "—")))
        self.hist_info.resizeColumnsToContents()
        gnl = h["_geral"]
        txt = (f"Um {gnl['Um']:.2f} V · Ue {gnl['Ue']:.2f} V · Im {gnl['Im']:.1f} A · Ie {gnl['Ie']:.1f} A · "
               f"P {gnl['P'] / 1000:.2f} kW<br>Limiares: U {gnl['u_thr']:.1f} V · I {gnl['i_thr']:.0f} A")
        modo = self._modo_janela(s, w)
        if modo == "curto_circuito":
            if "Vm" in gnl:
                txt += f"<br>Gota: Vm {gnl['Vm']:.2f} mm³ · Dm {gnl['Dm']:.2f} mm"
        else:
            txt += "<br>Gota (Vm, Dm): não aplicável — só vale em curto-circuito"
        if modo is not None:
            txt += f"<br>Modo predominante (aba Transferência): {MODO_NOME.get(modo, 'sem predominância')}"
        if modo in ("pulsado", "ca", "sem_curto"):
            txt += ("<br><b>Atenção:</b> neste modo T, Tc e Ta não representam transferências de metal "
                    "(o limiar de tensão cruza a forma de onda da fonte)")
        self.hist_gen.setText(txt.replace(".", ","))
        self._draw_hist()

    def _modo_janela(self, s, w):
        """Modo predominante do intervalo dos histogramas; None se a fonte não é MIG/MAG."""
        if self.aba_tr.processo[s] == NAO_CLASSIFICAR:
            return None
        r = classificar_ensaio(w[f"U{s}"], w[f"I{s}"], self.aba_tr.parametros() or ParTransf())
        return r["predominante"] if r["janelas"] else "indeterminado"

    def _ref_va(self, s):
        try:
            return float(self.info_fields[(s, "Vel. arame de ref. (m/min)")].text().replace(",", "."))
        except ValueError:
            return 0.0

    def _draw_hist(self):
        if not self._hist_cache:
            return
        k = ["T", "Ta", "Tc", "Ip", "Up", "Ds", "Dd"][self.h_kind.currentIndex()]
        hs = self._hist_cache[k]
        edges, cnt = hs.bins()
        self.hist_plot.clear()
        s = self.h_src.currentIndex() + 1
        bw = (edges[1] - edges[0]) * 0.85
        bars = pg.BarGraphItem(x=(edges[:-1] + edges[1:]) / 2, height=cnt, width=bw,
                               brush=SRC_COLOR[s], pen=pg.mkPen(SURFACE, width=2))
        self.hist_plot.addItem(bars)
        self.hist_plot.setLabel("bottom", f"{hs.name} ({hs.unit})")
        self.hist_plot.setTitle(f"{hs.name} — n={hs.total}, média {hs.mean:.2f} {hs.unit}, D.R. {hs.rel:.1f}%",
                                color=TEXT)

    def load_ui(self):
        t0 = self.ui_t0.value()
        w = self.acq.window(t0, t0 + self.ui_len.value())
        for s in (1, 2):
            self.ui_sc[s].setData(w[f"I{s}"], w[f"U{s}"])

    # ------------------------------------------------------------------ ciclo de atualização
    def _tick(self):
        st = self.acq.status
        a, b = self.acq.available()
        self.inst_avail.setText(f"Disponível: {a:.1f} – {b:.1f} s")
        if self.live and not st.running:
            self.stop_acq()
        if self.live:
            tb = float(self.inst_tb.currentText())
            w = self.acq.latest(tb)
            if self.tabs.currentIndex() == 0:
                self.inst.set_data(w["t"], w)
            self._ticks = getattr(self, "_ticks", 0) + 1
            if self._ticks % 10 == 0:                     # transferência ao vivo: último 1 s, 1×/s
                vivo = self.aba_tr.atualizar_vivo()
                self.tr_status.setText(f"Transferência: {vivo}" if vivo else "")
            if self.tabs.currentIndex() == 1 and self._ticks % 10 == 0:   # médias: 1 Hz basta
                t, d = self._means_data()
                if t is not None:
                    self.means.set_data(t, d)
        else:
            w = self.acq.window(self.inst_t0.value(), self.inst_t0.value() + float(self.inst_tb.currentText()))
            if self.tabs.currentIndex() == 1 and getattr(self, "_means_drawn", None) != self.acq.total:
                self._means_drawn = self.acq.total
                t, d = self._means_data()
                if t is not None:
                    self.means.set_data(t, d)
        while st.messages:
            self._log(st.messages.pop(0))
        vals = {"Tempo": b, "Bateria": st.battery_v}
        for s in (1, 2):
            if len(w["t"]):
                for q in ("U", "I", "Va", "Vz"):
                    vals[f"{q}{s}"] = float(np.mean(w[f"{q}{s}"]))
                vals[f"P{s}"] = float(np.mean(w[f"U{s}"] * w[f"I{s}"])) / 1000
            vals[f"Qm{s}"] = self.acq.wire_total(s)
        self.panel.update_values(vals)
        if st.running:
            ok = st.frames_per_s == 0 or abs(st.frames_per_s - FS) < 0.02 * FS
            self.conn.setText(f"● Adquirindo — {st.source}")
            self.conn.setStyleSheet(f"color:{'#0aac23' if ok else '#d28e05'};font-weight:bold;padding:0 8px;")
        else:
            self.conn.setText("● Parado (modo análise)" if b > 0 else "● Desconectado")
            self.conn.setStyleSheet(f"color:{TEXT2 if b > 0 else '#eb6263'};font-weight:bold;padding:0 8px;")
        self.diag["Modo de abertura"].setText(st.source or "--")
        self.diag["Taxa de quadros medida (esperado 5000/s)"].setText(f"{st.frames_per_s:.0f} quadros/s" if st.frames_per_s else "--")
        self.diag["Alinhamento de quadro"].setText(f"deslocamento {st.align_offset}, confiança {st.align_conf:.2f}")
        bat = st.battery_v
        self.diag["Bateria"].setText(f"{bat:.2f} V" + ("  ⚠ recarregar (< 11,8 V)" if bat < self.cal["UbatMin"] else "")
                                     if np.isfinite(bat) else "--")
        self.diag["Palavras descartadas"].setText(str(st.dropped_words))
        self.diag["Sobrecargas do driver"].setText(str(st.overflows))
