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


def autoteste(argv: list[str]) -> int:
    """Teste sem janela do executável empacotado (CI e suporte): SAQUES.exe --autoteste [ensaio.aqi].

    Confere Qt (plataforma offscreen), PortAudio do sounddevice, protocolo e análise.
    O exe não tem console: o resultado vai para saques_autoteste.txt na pasta atual e para o código de saída.
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    linhas, ok = [], True

    def checar(nome, cond, extra=""):
        nonlocal ok
        ok &= bool(cond)
        linhas.append(f"{'OK ' if cond else 'ERRO'} {nome} {extra}".rstrip())

    try:
        import numpy as np
        import sounddevice  # carrega a DLL do PortAudio empacotada
        from saques import __version__, FS
        from saques.calibration import Calibration
        from saques.protocol import decode, encode, CHANNELS
        from saques.analysis import transfer_histograms
        from saques.files import read_aqi
        linhas.append(f"SAQUES {__version__} | PortAudio {sounddevice.get_portaudio_version()[1]}")
        app = QtWidgets.QApplication(sys.argv[:1])
        base, assets = base_paths()
        from saques.ui.main_window import MainWindow
        w = MainWindow(base, assets)
        checar("janela principal", w.windowTitle().startswith("SAQUES"))
        cal = Calibration.load(base / "SAPV4.CNF") if (base / "SAPV4.CNF").exists() else Calibration()
        n = 10 * FS  # ciclos de 10 ms: 8 ms de arco (22 V) e 2 ms de curto (3 V)
        fase = np.arange(n) % 50
        sig = {c: np.zeros(n) for c in CHANNELS}
        sig["U1"] = np.where(fase < 40, 22.0, 3.0)
        sig["I1"] = np.where(fase < 40, 150.0, 250.0)
        d = decode(encode(sig, cal), cal)
        h = transfer_histograms(d["U1"], d["I1"])
        checar("período sintético 10 ms", abs(h["T"].mean - 10.0) < 0.05, f"({h['T'].mean:.3f} ms)")
        checar("curto sintético 2 ms", abs(h["Tc"].mean - 2.0) < 0.05, f"({h['Tc'].mean:.3f} ms)")
        if argv:
            s, _ = read_aqi(argv[0])
            h = transfer_histograms(s["U1"], s["I1"])
            checar(f"ensaio {Path(argv[0]).name}", h["T"].total > 0 and np.isfinite(h["T"].mean),
                   f"({h['T'].total} períodos, média {h['T'].mean:.2f} ms)")
        w.close()
        app.quit()
    except Exception:
        ok = False
        linhas.append("ERRO exceção\n" + traceback.format_exc())
    linhas.append("RESULTADO: " + ("OK" if ok else "FALHOU"))
    texto = "\n".join(linhas)
    Path("saques_autoteste.txt").write_text(texto + "\n", encoding="utf-8")
    if sys.stdout:
        print(texto)
    return 0 if ok else 1


def main():
    if "--autoteste" in sys.argv:
        i = sys.argv.index("--autoteste")
        sys.exit(autoteste(sys.argv[i + 1:]))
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
