"""Aba "Calibração": ajuste dos coeficientes do SAPV4.CNF com valores de referência medidos pelo usuário.

Tensão com fonte CC, corrente com CA de 60 Hz (alicate true RMS), vazão e velocidade do arame com valores
estáveis. Cada ponto é confirmado por botão e usa os últimos 2 s de bruto do hardware (Acquirer.raw_latest).
"""
from __future__ import annotations

import math
import shutil
from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from .. import calibrar as cb
from ..calibration import Calibration

CAPTURA_S = 2.0
OPCOES = [("U", "Tensão (fonte CC)"), ("I", "Corrente (CA 60 Hz)"), ("Vz", "Vazão de gás"), ("Va", "Velocidade do arame")]
COLS = ["Ponto", "Referência", "Média do bruto", "RMS do bruto", "Freq. (Hz)", "Calculado", "Resíduo"]


def br(x: float, casas: int = 2) -> str:
    return "—" if x is None or not math.isfinite(x) else f"{x:.{casas}f}".replace(".", ",")


def coef(x: float) -> str:
    return "—" if not math.isfinite(x) else f"{x:.6g}".replace(".", ",")


class AbaCalibracao(QtWidgets.QWidget):
    """Usa da janela principal: acq, cal, cnf_path, base_dir, live, usar_calibracao() e _log()."""

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.pontos: dict[str, list[cb.Ponto]] = {}
        self.ajuste: cb.Ajuste | None = None
        v = QtWidgets.QVBoxLayout(self)

        top = QtWidgets.QHBoxLayout()
        self.grand = QtWidgets.QComboBox()
        for g, nome in OPCOES:
            self.grand.addItem(nome, g)
        self.fonte = QtWidgets.QComboBox()
        self.fonte.addItems(["Fonte 1", "Fonte 2"])
        top.addWidget(QtWidgets.QLabel("Grandeza:"))
        top.addWidget(self.grand)
        top.addWidget(QtWidgets.QLabel("Entrada:"))
        top.addWidget(self.fonte)
        top.addStretch(1)
        self.arquivo = QtWidgets.QLabel()
        self.arquivo.setStyleSheet("color:#9c9c9c;")
        top.addWidget(self.arquivo)
        v.addLayout(top)

        self.instr = QtWidgets.QLabel(wordWrap=True)
        self.instr.setStyleSheet("padding:6px;border:1px solid #3a3a3a;border-radius:4px;")
        v.addWidget(self.instr)

        cap = QtWidgets.QGroupBox("Leitura atual (últimos 2 s)")
        f = QtWidgets.QHBoxLayout(cap)
        self.leitura = QtWidgets.QLabel("Inicie a aquisição (botão Iniciar) com o SAQUES conectado.")
        self.leitura.setStyleSheet("font-family:Consolas,monospace;")
        f.addWidget(self.leitura, 1)
        f.addWidget(QtWidgets.QLabel("Valor de referência:"))
        self.ref = QtWidgets.QLineEdit(placeholderText="ex.: 24,5")
        self.ref.setValidator(QtGui.QRegularExpressionValidator(QtCore.QRegularExpression(r"^-?\d{0,5}([.,]\d{0,4})?$")))
        self.ref.setMaximumWidth(110)
        self.ref.returnPressed.connect(self.confirmar)
        f.addWidget(self.ref)
        self.unid = QtWidgets.QLabel()
        f.addWidget(self.unid)
        self.bt_conf = QtWidgets.QPushButton("Confirmar ponto", clicked=self.confirmar)
        f.addWidget(self.bt_conf)
        v.addWidget(cap)

        self.tab = QtWidgets.QTableWidget(0, len(COLS))
        self.tab.setHorizontalHeaderLabels(COLS)
        self.tab.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.tab.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.tab.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.tab.verticalHeader().setVisible(False)
        v.addWidget(self.tab, 1)

        hb = QtWidgets.QHBoxLayout()
        hb.addWidget(QtWidgets.QPushButton("Remover ponto selecionado", clicked=self.remover))
        hb.addWidget(QtWidgets.QPushButton("Limpar pontos", clicked=self.limpar))
        self.inverter = QtWidgets.QCheckBox("Inverter polaridade da corrente")
        self.inverter.setToolTip("O RMS não tem sinal: a polaridade vem do CNF atual. Marque se a corrente aparece "
                                 "invertida (sensor montado ao contrário).")
        self.inverter.toggled.connect(self.recalcular)
        hb.addWidget(self.inverter)
        hb.addStretch(1)
        v.addLayout(hb)

        self.result = QtWidgets.QLabel(wordWrap=True, textFormat=QtCore.Qt.RichText)
        self.result.setStyleSheet("padding:6px;")
        v.addWidget(self.result)
        self.bt_salvar = QtWidgets.QPushButton("Aplicar e salvar no SAPV4.CNF", clicked=self.salvar, enabled=False)
        v.addWidget(self.bt_salvar, 0, QtCore.Qt.AlignRight)

        self.grand.currentIndexChanged.connect(self.trocar)
        self.fonte.currentIndexChanged.connect(self.trocar)
        self.timer = QtCore.QTimer(self, interval=500, timeout=self.atualizar_leitura)
        self.timer.start()
        self.trocar()

    # ------------------------------------------------------------------ estado
    @property
    def canal(self) -> str:
        return f"{self.grand.currentData()}{self.fonte.currentIndex() + 1}"

    @property
    def g(self) -> str:
        return self.grand.currentData()

    def _num_ref(self) -> float | None:
        t = self.ref.text().strip().replace(",", ".")
        try:
            return float(t)
        except ValueError:
            return None

    def trocar(self):
        nome, un, tipo, texto = cb.GRANDEZAS[self.g]
        extra = ("A referência é o valor <b>eficaz (RMS)</b>; a frequência medida aparece na leitura."
                 if tipo == "ca" else "Espere o valor estabilizar antes de confirmar.")
        if self.g == "Vz":
            extra += " A calibração da vazão é linear (desliga o polinômio do sensor, se houver)."
        if self.g == "Va":
            extra += " O bruto da velocidade vai de 0 a 255: evite valores no limite."
        self.instr.setText(f"<b>{nome}, entrada {self.canal[-1]}.</b> {texto} Digite o valor e clique em "
                           f"<b>Confirmar ponto</b>. São precisos pelo menos {cb.MIN_PONTOS} pontos, bem afastados "
                           f"e cobrindo a faixa de uso. {extra}")
        self.unid.setText(un)
        self.inverter.setVisible(tipo == "ca")
        self.arquivo.setText(f"Arquivo: {self.win.cnf_path}")
        self.preencher()

    def atualizar_leitura(self):
        if not self.isVisible():
            return
        if not self.win.live:
            self.leitura.setText("Inicie a aquisição (botão Iniciar) com o SAQUES conectado.")
            self.bt_conf.setEnabled(False)
            return
        q = self.win.acq.raw_latest(CAPTURA_S)
        self.bt_conf.setEnabled(len(q) >= CAPTURA_S * 5000 * 0.9)
        if len(q) == 0:
            self.leitura.setText("Aguardando dados…")
            return
        m = cb.medir(q, self.canal)
        cal = self.win.cal
        a, b = cal[f"Angular{self.canal}"], cal[f"Linear{self.canal}"]
        un = cb.GRANDEZAS[self.g][1]
        if cb.GRANDEZAS[self.g][2] == "ca":
            atual = f"{br(abs(a) * m.rms_ca, 1)} {un} RMS"
            self.leitura.setText(f"média {br(m.media, 1)} | RMS {br(m.rms_ca, 1)} | {br(m.freq, 1)} Hz | "
                                 f"pela calibração atual: {atual}")
        else:
            sat = "  ⚠ no limite do byte" if self.g == "Va" and m.maximo >= 255 else ""
            self.leitura.setText(f"média {br(m.media, 1)} (mín {br(m.minimo, 0)}, máx {br(m.maximo, 0)}) | "
                                 f"pela calibração atual: {br(m.media * a + b, 3)} {un}{sat}")

    # ------------------------------------------------------------------ pontos
    def confirmar(self):
        ref = self._num_ref()
        if ref is None:
            QtWidgets.QMessageBox.warning(self, "Calibração", "Digite o valor de referência medido.")
            return
        if not self.win.live:
            QtWidgets.QMessageBox.warning(self, "Calibração", "Inicie a aquisição antes de confirmar o ponto.")
            return
        q = self.win.acq.raw_latest(CAPTURA_S)
        if len(q) < CAPTURA_S * 5000 * 0.9:
            QtWidgets.QMessageBox.warning(self, "Calibração", "Ainda não há 2 s de dados. Aguarde e confirme de novo.")
            return
        m = cb.medir(q, self.canal)
        self.adicionar(cb.Ponto(ref, m.media, m.rms_ca, m.freq, m.n))
        self.ref.clear()
        self.ref.setFocus()

    def adicionar(self, p: cb.Ponto):
        self.pontos.setdefault(self.canal, []).append(p)
        self.win._log(f"Calibração {self.canal}: ponto {len(self.pontos[self.canal])} = {br(p.ref, 3)} "
                      f"(bruto média {br(p.media, 1)}, RMS {br(p.rms_ca, 1)})")
        self.preencher()

    def remover(self):
        r = self.tab.currentRow()
        lst = self.pontos.get(self.canal, [])
        if 0 <= r < len(lst):
            del lst[r]
            self.preencher()

    def limpar(self):
        self.pontos[self.canal] = []
        self.preencher()

    def recalcular(self):
        self.preencher()

    def preencher(self):
        lst = self.pontos.get(self.canal, [])
        self.ajuste, erro = None, ""
        if len(lst) >= cb.MIN_PONTOS:
            try:
                sinal = self.win.cal[f"Angular{self.canal}"] * (-1 if self.inverter.isChecked() else 1)
                self.ajuste = cb.ajustar(self.canal, lst, sinal)
            except ValueError as e:
                erro = str(e)
        self.tab.setRowCount(len(lst))
        for i, p in enumerate(lst):
            r = self.ajuste.residuos[i] if self.ajuste else math.nan
            vals = [str(i + 1), br(p.ref, 3), br(p.media, 1), br(p.rms_ca, 1), br(p.freq, 1),
                    br(p.ref + r, 3), br(r, 3)]
            for j, t in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(t)
                it.setTextAlignment(QtCore.Qt.AlignCenter)
                self.tab.setItem(i, j, it)
        cal = self.win.cal
        a0, b0 = cal[f"Angular{self.canal}"], cal[f"Linear{self.canal}"]
        if self.ajuste:
            aj = self.ajuste
            txt = (f"<b>Ajuste de {self.canal}</b>: Angular {coef(a0)} → <b>{coef(aj.angular)}</b>, "
                   f"Linear {coef(b0)} → <b>{coef(aj.linear)}</b>, R² {br(aj.r2, 6)}, "
                   f"resíduo máximo {br(aj.residuo_max, 3)} {cb.GRANDEZAS[self.g][1]}")
            avisos = aj.avisos + cb.coeficientes(self.canal, aj, cal.values)[1]
            if avisos:
                txt += "<br><span style='color:#f0c060'>⚠ " + "<br>⚠ ".join(avisos) + "</span>"
        elif erro:
            txt = f"<span style='color:#f08080'>{erro}</span>"
        else:
            txt = (f"Atual: Angular{self.canal} = {coef(a0)}, Linear{self.canal} = {coef(b0)}. "
                   f"{len(lst)} de {cb.MIN_PONTOS} pontos confirmados.")
        self.result.setText(txt)
        self.bt_salvar.setEnabled(self.ajuste is not None)

    # ------------------------------------------------------------------ gravação
    def salvar(self, _=False, destino: Path | None = None, perguntar: bool = True) -> Path | None:
        aj, canal, lst = self.ajuste, self.canal, self.pontos.get(self.canal, [])
        if aj is None:
            return None
        cal = self.win.cal
        novos, _av = cb.coeficientes(canal, aj, cal.values)
        alvo = Path(destino or self.win.cnf_path)
        if perguntar:
            r = QtWidgets.QMessageBox.question(
                self, "Calibração", f"Gravar os novos coeficientes de {canal} em\n{alvo}?\n\n"
                f"Uma cópia do arquivo atual fica ao lado (SAPV4.CNF.bak-…).")
            if r != QtWidgets.QMessageBox.Yes:
                return None
        agora = datetime.now()
        ts = agora.strftime("%Y%m%d_%H%M%S")
        texto = alvo.read_text("latin-1") if alvo.exists() else ""
        novo = cb.gravar_cnf(texto, novos, cb.comentario(canal, lst, aj, agora))
        try:
            if alvo.exists():
                shutil.copy2(alvo, alvo.with_name(f"{alvo.name}.bak-{ts}"))
            tmp = alvo.with_name(alvo.name + ".tmp")
            tmp.write_bytes(novo.encode("latin-1", "replace"))
            tmp.replace(alvo)                                    # gravação atômica
        except PermissionError:
            if not perguntar:
                raise
            QtWidgets.QMessageBox.warning(
                self, "Calibração", f"Sem permissão para gravar em\n{alvo.parent}\n\nO programa foi instalado para "
                "todos os usuários. Escolha outro local agora e copie o arquivo para a pasta do programa como "
                "administrador, ou reinstale só para o seu usuário.")
            p, _f = QtWidgets.QFileDialog.getSaveFileName(self, "Salvar SAPV4.CNF", str(self.win.base_dir / "SAPV4.CNF"),
                                                         "CNF (*.CNF)")
            if not p:
                return None
            return self.salvar(destino=Path(p), perguntar=False)
        anterior = (cal[f"Angular{canal}"], cal[f"Linear{canal}"])
        reg = Path(self.win.base_dir) / f"calibracao_{canal}_{ts}.csv"
        try:
            reg.write_text(cb.registro_csv(canal, lst, aj, anterior, agora), encoding="utf-8-sig")
        except OSError:
            reg = None
        self.win.usar_calibracao(Calibration.load(alvo))      # vale já nesta sessão
        self.win._log(f"Calibração {canal} gravada em {alvo}" + (f"; registro em {reg}" if reg else ""))
        self.pontos[canal] = []
        self.preencher()
        self.result.setText(f"<b>{canal} calibrado</b> e gravado em {alvo}."
                            + (f"<br>Registro dos pontos: {reg}" if reg else ""))
        return alvo
