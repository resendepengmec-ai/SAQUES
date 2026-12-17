"""Aba "Transferência": caracterização automática do modo de transferência metálica, por janela e por fonte."""
from __future__ import annotations

import math
from collections import deque
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from ..transferencia import (MODOS, NOMES, SEM_PREDOMINANCIA, Parametros, classificar, classificar_ensaio,
                             csv_janelas, faixa_arco)

TEXT2 = "#9c9c9c"
SRC_COLOR = {1: "#338ced", 2: "#e76624"}
NAO_CLASSIFICAR = "Outro processo (não classificar)"
LIMITES = (
    "<b>Limites.</b> Em <i>pulsado</i> e <i>corrente alternada</i> o rótulo descreve a forma de onda imposta pela "
    "fonte, não \"uma gota por pulso\". O sinal elétrico não mede diâmetro de gota nem distingue submodos: a "
    "confirmação exige filmagem de alta velocidade. Só vale para MIG/MAG. "
    "<b>Validação:</b> curto-circuito, pulsado e corrente alternada foram conferidos nos 11 ensaios de exemplo; "
    "<b>globular, goticular e misto não têm ensaio real</b> e só foram testados com sinais sintéticos. "
    "Os limiares foram ajustados nesses mesmos ensaios (Fcc de 3 % e limiar X: Resende, 2007).")
COLS = [("Início (s)", None), ("Fim (s)", None), ("Modo", None), ("Fcc (%)", "fcc"), ("Curtos/s", "f_curto"),
        ("DP I (%)", "dp_i"), ("P95/P10", "razao_i"), ("Pulsos/s", "f_pulso"), ("Var. período (%)", "reg_pulso"),
        ("Ligados a curto", "assoc"), ("IVcc", "ivcc"), ("Motivo", None)]


def nome_modo(m: str) -> str:
    return "Sem predominância" if m == SEM_PREDOMINANCIA else NOMES.get(m, m)


def br(x: float, casas: int = 1) -> str:
    return "—" if x is None or not math.isfinite(x) else f"{x:.{casas}f}".replace(".", ",")


class AbaTransferencia(QtWidgets.QWidget):
    """Precisa de ``acq`` (Acquirer: window, latest) e da pasta para exportar."""

    def __init__(self, acq, base_dir: Path, parent=None):
        super().__init__(parent)
        self.acq, self.base_dir = acq, base_dir
        self.processo = {1: "MIG/MAG", 2: "MIG/MAG"}
        self.ultimo = None                     # (fonte, resultado de classificar_ensaio)
        self.vivo = {1: deque(maxlen=3), 2: deque(maxlen=3)}
        self.rotulo_vivo = {1: None, 2: None}
        v = QtWidgets.QVBoxLayout(self)
        ctl = QtWidgets.QHBoxLayout()
        self.src = QtWidgets.QComboBox()
        self.src.addItems(["Fonte 1", "Fonte 2"])
        self.proc = QtWidgets.QComboBox()
        self.proc.addItems(["MIG/MAG", NAO_CLASSIFICAR])
        self.t0 = QtWidgets.QDoubleSpinBox(decimals=2, maximum=1e6)
        self.t1 = QtWidgets.QDoubleSpinBox(decimals=2, maximum=1e6, value=5)
        self.x = QtWidgets.QLineEdit(placeholderText="vazio = não calibrado")
        self.x.setValidator(QtGui.QRegularExpressionValidator(QtCore.QRegularExpression(r"^\d{0,3}([.,]\d{0,2})?$")))
        self.x.setMinimumWidth(190)
        self.x.setToolTip("Limiar X do desvio padrão relativo da corrente (%), que separa globular de goticular.\n"
                          "Depende de arame, gás e fonte (Resende, 2007). Sem valor padrão.")
        for wd in (QtWidgets.QLabel("Fonte:"), self.src, QtWidgets.QLabel("Processo:"), self.proc,
                   QtWidgets.QLabel("T. inicial"), self.t0, QtWidgets.QLabel("T. final"), self.t1,
                   QtWidgets.QPushButton("Trecho com arco", clicked=self.sugerir),
                   QtWidgets.QLabel("Limiar X (%):"), self.x,
                   QtWidgets.QPushButton("Classificar", clicked=self.classificar),
                   QtWidgets.QPushButton("Exportar CSV", clicked=self.exportar)):
            ctl.addWidget(wd)
        ctl.addStretch(1)
        v.addLayout(ctl)
        self.src.currentIndexChanged.connect(lambda k: self.proc.setCurrentText(self.processo[k + 1]))
        self.proc.currentTextChanged.connect(lambda t: self.processo.__setitem__(self.src.currentIndex() + 1, t))
        self.rotulo = QtWidgets.QLabel("Escolha a fonte e o intervalo e clique em Classificar.")
        self.rotulo.setStyleSheet("font-size:15pt;font-weight:bold;padding:4px 2px;")
        self.motivo = QtWidgets.QLabel("")
        self.motivo.setWordWrap(True)
        self.motivo.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.vivo_lbl = QtWidgets.QLabel("")
        self.vivo_lbl.setStyleSheet(f"color:{TEXT2};")
        v.addWidget(self.rotulo)
        v.addWidget(self.motivo)
        v.addWidget(self.vivo_lbl)
        # faixa temporal: uma linha por modo (o modo se lê pelo texto do eixo; a cor é a da fonte)
        self.faixa = pg.PlotWidget()
        self.faixa.setMaximumHeight(230)
        self.faixa.setLabel("bottom", "t (s)")
        self.faixa.showGrid(x=True, alpha=0.2)
        eixo = self.faixa.getAxis("left")
        eixo.setTicks([[(k, NOMES[m]) for k, m in enumerate(MODOS)]])
        eixo.setWidth(150)
        self.faixa.setYRange(-0.6, len(MODOS) - 0.4)
        self.faixa.setMouseEnabled(y=False)
        v.addWidget(self.faixa)
        self.tab = QtWidgets.QTableWidget(alternatingRowColors=True)
        self.tab.setColumnCount(len(COLS))
        self.tab.setHorizontalHeaderLabels([c for c, _ in COLS])
        self.tab.verticalHeader().setVisible(False)
        self.tab.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.tab, 1)
        lim = QtWidgets.QLabel(LIMITES)
        lim.setWordWrap(True)
        lim.setStyleSheet(f"color:{TEXT2};padding:4px;")
        v.addWidget(lim)

    # ------------------------------------------------------------------ parâmetros
    def parametros(self) -> Parametros | None:
        t = self.x.text().strip().replace(",", ".")
        if not t:
            return Parametros()
        try:
            x = float(t)
        except ValueError:
            return None
        return Parametros(x_dp=x) if x > 0 else None

    def sugerir(self):
        s = self.src.currentIndex() + 1
        a, b = self.acq.available()
        w = self.acq.window(a, b)
        if not len(w["t"]):
            return
        i0, i1 = faixa_arco(w[f"I{s}"])
        if i1 > i0:
            self.t0.setValue(w["t"][i0])
            self.t1.setValue(w["t"][i1 - 1])

    # ------------------------------------------------------------------ classificação do intervalo
    def classificar(self):
        s = self.src.currentIndex() + 1
        if self.processo[s] == NAO_CLASSIFICAR:
            self.ultimo = None
            self.rotulo.setText(f"Fonte {s}: não classificada")
            self.motivo.setText("Processo marcado como \"outro processo\": o classificador só vale para MIG/MAG.")
            self.tab.setRowCount(0)
            self.faixa.clear()
            return
        p = self.parametros()
        if p is None:
            self.motivo.setText("Limiar X inválido: informe um número maior que zero ou deixe o campo vazio.")
            return
        w = self.acq.window(self.t0.value(), self.t1.value())
        if not len(w["t"]):
            self.motivo.setText("Sem dados no intervalo.")
            return
        r = classificar_ensaio(w[f"U{s}"], w[f"I{s}"], p, t0=float(w["t"][0]))
        self.ultimo = (s, r)
        jan = r["janelas"]
        if not jan:
            self.rotulo.setText(f"Fonte {s}: intervalo menor que uma janela de {br(p.janela_s, 0)} s")
            self.motivo.setText("")
        else:
            pr = r["predominante"]
            pct = r["percentual"].get(pr)
            extra = f" — {br(pct, 0)}% das {r['com_arco']} janelas com arco" if pct is not None else ""
            self.rotulo.setText(f"Fonte {s}: {nome_modo(pr)}{extra}")
            self.rotulo.setStyleSheet(f"font-size:15pt;font-weight:bold;padding:4px 2px;color:{SRC_COLOR[s]};")
            dist = ", ".join(f"{nome_modo(m)} {br(v, 0)}%" for m, v in sorted(r["percentual"].items(), key=lambda kv: -kv[1]) if v)
            exemplo = next((j for j in jan if j.modo == pr), jan[0])
            self.motivo.setText(f"Janelas com arco: {dist or 'nenhuma'}.\nExemplo (janela de {br(exemplo.t0, 1)} s): {exemplo.motivo}")
        self._tabela(jan)
        self._faixa(jan, s)

    def _tabela(self, jan):
        self.tab.setRowCount(len(jan))
        for r, j in enumerate(jan):
            vals = []
            for nome, k in COLS:
                if nome == "Início (s)":
                    vals.append(br(j.t0, 2))
                elif nome == "Fim (s)":
                    vals.append(br(j.t1, 2))
                elif nome == "Modo":
                    vals.append(NOMES[j.modo])
                elif nome == "Motivo":
                    vals.append(j.motivo)
                elif k == "assoc":
                    vals.append(br(100 * j.medidas.get(k, math.nan), 0) + ("%" if math.isfinite(j.medidas.get(k, math.nan)) else ""))
                else:
                    vals.append(br(j.medidas.get(k, math.nan), 2 if k in ("razao_i", "ivcc") else 1))
            for c, txt in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(txt)
                if c == len(COLS) - 1:
                    it.setToolTip(txt)
                self.tab.setItem(r, c, it)
        self.tab.resizeColumnsToContents()

    def _faixa(self, jan, s):
        self.faixa.clear()
        if not jan:
            return
        x0 = np.array([j.t0 for j in jan])
        larg = np.array([j.t1 - j.t0 for j in jan])
        y = np.array([MODOS.index(j.modo) for j in jan], float)
        self.faixa.addItem(pg.BarGraphItem(x0=x0, width=larg * 0.96, y=y, height=0.6, brush=SRC_COLOR[s],
                                           pen=pg.mkPen(None)))
        self.faixa.setXRange(x0[0], x0[-1] + larg[-1], padding=0.01)

    def exportar(self):
        if not self.ultimo or not self.ultimo[1]["janelas"]:
            self.motivo.setText("Classifique um intervalo antes de exportar.")
            return
        s, r = self.ultimo
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Exportar classificação", str(self.base_dir / f"transferencia_fonte{s}.csv"), "CSV (*.csv)")
        if p:
            Path(p).write_text(csv_janelas(r["janelas"], s), encoding="cp1252", errors="replace")

    # ------------------------------------------------------------------ ao vivo (chamado 1×/s pela janela)
    def atualizar_vivo(self) -> str:
        """Classifica o último 1 s de cada fonte MIG/MAG; o rótulo só muda após 3 janelas iguais seguidas.
        Devolve o texto curto para a barra de status."""
        p = self.parametros() or Parametros()
        w = self.acq.latest(p.janela_s)
        partes = []
        for s in (1, 2):
            if self.processo[s] == NAO_CLASSIFICAR:
                continue
            if len(w["t"]) >= int(p.janela_s * p.fs) - 1:
                self.vivo[s].append(classificar(w[f"U{s}"], w[f"I{s}"], p).modo)
            if len(self.vivo[s]) == 3 and len(set(self.vivo[s])) == 1:
                self.rotulo_vivo[s] = self.vivo[s][0]
            if self.rotulo_vivo[s] and self.rotulo_vivo[s] != "sem_arco":
                partes.append(f"F{s}: {NOMES[self.rotulo_vivo[s]]}")
        txt = " · ".join(partes)
        self.vivo_lbl.setText(f"Ao vivo (último 1 s, troca após 3 janelas iguais): {txt or 'sem arco'}")
        return txt

    def zerar_vivo(self):
        for s in (1, 2):
            self.vivo[s].clear()
            self.rotulo_vivo[s] = None
        self.vivo_lbl.setText("")
