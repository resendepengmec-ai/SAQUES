"""Gera as capturas de tela do relatório (Qt offscreen). Uso: python tools/screenshots.py PASTA_AQI SAIDA"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore, QtWidgets  # noqa: E402

from saques.device import SimSource  # noqa: E402
from saques.files import read_aqi  # noqa: E402
from saques.ui.main_window import MainWindow  # noqa: E402

src_dir, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
app = QtWidgets.QApplication(sys.argv)
w = MainWindow(ROOT / "tests", ROOT / "assets")
w.resize(1440, 900)
w.show()


def pump(sec=0.3):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def shot(name):
    pump(0.4)
    w.grab().save(str(out / f"{name}.png"))
    print("ok", name)


# 1) aquisição "ao vivo" via simulador (duplo arame: duas fontes)
sig, _ = read_aqi(src_dir / "Duplo_Arame.aqi")
w.acq.start(SimSource(sig, w.cal, speed=1.0))
w.live = True
w.btn_start.setEnabled(False)
w.btn_stop.setEnabled(True)
w.inst_tb.setCurrentText("0.1")
pump(4.5)
w.tabs.setCurrentIndex(0)
shot("01_instantaneos_ao_vivo")
w.tabs.setCurrentIndex(6)
shot("07_diagnostico")
w.stop_acq()

# 2) análise de arquivo: pulsado
sig, hdr = read_aqi(src_dir / "PulsadoER70.aqi")
w.open_signals(sig, hdr, "PulsadoER70.aqi")
w.inst_tb.setCurrentText("0.1")
w.inst_t0.setValue(5.0)
w.load_inst()
w.tabs.setCurrentIndex(0)
shot("02_instantaneos_pulsado")
w.tabs.setCurrentIndex(1)
shot("03_medias")
w.tabs.setCurrentIndex(2)
w.tab_kind.setCurrentIndex(2)
w.load_table()
shot("04_tabela")
w.h_t0.setValue(2.0)
w.h_t1.setValue(8.0)
w.h_kind.setCurrentIndex(3)
w.load_hist()
w.tabs.setCurrentIndex(3)
shot("05_histograma")

# 3) curto-circuito: U×I e período de transferência
sig, hdr = read_aqi(src_dir / "CCI309.aqi")
w.open_signals(sig, hdr, "CCI309.aqi")
w.ui_t0.setValue(6.0)
w.ui_len.setValue(1.0)
w.load_ui()
w.tabs.setCurrentIndex(4)
shot("06_UxI_curto")
w.h_t0.setValue(5)
w.h_t1.setValue(12)
w.h_kind.setCurrentIndex(0)
w.load_hist()
w.tabs.setCurrentIndex(3)
shot("05b_histograma_curto")
w.tabs.setCurrentIndex(5)
shot("08_informacoes")

# 4) médias de arquivo .aqm (cc1) — inclui arame e gás
from saques.files import read_aqm  # noqa: E402
means, dt, info = read_aqm(src_dir / "cc1.aqm")
w.acq.load_means(means, dt)
w._fill_info(info)
w._means_drawn = None
w.tabs.setCurrentIndex(1)
shot("03b_medias_aqm_cc1")
w.tabs.setCurrentIndex(5)
shot("08_informacoes")
sig, hdr = read_aqi(src_dir / "t4.aqi")
w.open_signals(sig, hdr, "t4.aqi")
w.inst_tb.setCurrentText("2")
w.inst_t0.setValue(3.0)
w.load_inst()
w.tabs.setCurrentIndex(0)
shot("02b_instantaneos_t4_arame_gas")
