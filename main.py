"""Ponto de entrada do SAQUES."""
import os
import sys
import traceback
from pathlib import Path

from PySide6 import QtWidgets


def base_paths():
    here = Path(__file__).resolve().parent
    if os.environ.get("SAQUES_DATA"):  # versão portátil: o lançador define a pasta de dados
        data = Path(os.environ["SAQUES_DATA"])
        data.mkdir(parents=True, exist_ok=True)
        return data, here / "assets"
    if getattr(sys, "frozen", False):  # PyInstaller: dados do usuário fora de Arquivos de Programas
        exe_dir = Path(sys.executable).parent
        data = Path.home() / "Documents" / "SAQUES"
        data.mkdir(parents=True, exist_ok=True)
        return data, Path(getattr(sys, "_MEIPASS", exe_dir)) / "assets"
    return here, here / "assets"


def install_crash_log(data: Path):
    """pythonw não tem console: erros não tratados vão para saques_erro.log e para uma caixa de aviso."""
    log = data / "saques_erro.log"

    def hook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        try:
            with open(log, "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except OSError:
            pass
        if QtWidgets.QApplication.instance():
            QtWidgets.QMessageBox.critical(None, "SAQUES — erro",
                                           f"{value}\n\nDetalhes gravados em:\n{log}")
    sys.excepthook = hook


def main():
    base, assets = base_paths()
    install_crash_log(base)
    from saques.ui.main_window import MainWindow
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("SAQUES")
    w = MainWindow(base, assets)
    w.show()
    if len(sys.argv) > 1 and sys.argv[1].lower().endswith(".aqi"):
        from saques.files import read_aqi
        sig, hdr = read_aqi(sys.argv[1])
        w.open_signals(sig, hdr, sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
