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


def cnf_path(base: Path) -> Path:
    """SAPV4.CNF em uso. No executável instalado fica na pasta da instalação (a calibração vale para o
    equipamento, não para o usuário); instalações antigas o tinham em Documentos\\SAQUES."""
    if getattr(sys, "frozen", False) and not os.environ.get("SAQUES_DATA"):
        instalado = Path(sys.executable).parent / "SAPV4.CNF"
        antigo = base / "SAPV4.CNF"
        return instalado if instalado.exists() or not antigo.exists() else antigo
    return base / "SAPV4.CNF"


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


def ensaios_exemplo(argv: list[str], base: Path) -> list[Path]:
    """Ensaios .aqi/.aqm indicados (arquivos ou pastas) ou, sem argumento, os da pasta de exemplos."""
    if argv:
        alvos = [Path(a) for a in argv]
    else:
        here = Path(__file__).resolve().parent
        alvos = [p for p in (base / "exemplos", Path(sys.executable).parent / "exemplos", here / "exemplos")
                 if p.is_dir()][:1]
    out = []
    for a in alvos:
        out += sorted(p for p in a.iterdir() if p.suffix.lower() in (".aqi", ".aqm")) if a.is_dir() else [a]
    return out


def resumo_ensaio(arq: Path, np, read_aqi, read_aqm, transfer_histograms, window_stats, beads) -> str:
    """Análise completa de um ensaio, como na janela: fontes em uso, histogramas, médias de 1 s e cordões."""
    g = lambda x: f"{x:.6g}"
    if arq.suffix.lower() == ".aqm":
        means, dt, _ = read_aqm(arq)
        m = means[1]
        return f"(aqm: {len(m['Im'])} médias de {g(dt)} s; Im {g(float(np.mean(m['Im'])))} A, Um {g(float(np.mean(m['Um'])))} V)"
    sig, _ = read_aqi(arq)
    partes = [f"{len(sig['U1'])} amostras"]
    for f in (1, 2):
        u, i = sig[f"U{f}"], sig[f"I{f}"]
        if np.mean(np.abs(u)) < 2 or np.mean(np.abs(i)) < 5:
            continue  # fonte parada (mesmo critério do módulo web)
        h = transfer_histograms(u, i)
        st = window_stats(sig, f, 1.0)
        hs = " ".join(f"{k} {h[k].total}/{g(h[k].mean)}" for k in ("T", "Ta", "Tc", "Ip", "Up"))
        from saques.transferencia import classificar_ensaio, faixa_arco
        a, b = faixa_arco(i)
        tr = classificar_ensaio(u[a:b], i[a:b])
        partes.append(f"fonte {f}: {hs}; {len(st['Im'])} médias, {len(beads(st))} cordões; "
                      f"transferência {tr['predominante']} ({len(tr['janelas'])} janelas)")
        if not h["Ip"].total:
            raise ValueError(f"fonte {f} sem picos de corrente")
    return "(" + " | ".join(partes) + ")"


def autoteste(argv: list[str]) -> int:
    """Teste sem janela (CI e suporte): SAQUES.exe --autoteste [pasta ou ensaio .aqi/.aqm ...].

    Confere Qt (plataforma offscreen), PortAudio do sounddevice, protocolo e análise sintética e roda
    a análise completa em TODOS os ensaios da pasta de exemplos (sem argumento: procura "exemplos" na
    pasta de dados, ao lado do executável e na do código). Cada ensaio gera uma linha com os resultados
    em 6 algarismos: a CI exige saída idêntica entre o código-fonte e o executável empacotado.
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
        from saques.analysis import transfer_histograms, window_stats, beads
        from saques.files import read_aqi, read_aqm
        linhas.append(f"SAQUES {__version__} | PortAudio {sounddevice.get_portaudio_version()[1]}")
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
        base, assets = base_paths()
        from saques.ui.main_window import MainWindow
        cnf = cnf_path(base)
        w = MainWindow(base, assets, cnf)
        checar("janela principal", w.windowTitle().startswith("SAQUES"))
        cal = Calibration.load(cnf) if cnf.exists() else Calibration()
        n = 10 * FS  # ciclos de 10 ms: 8 ms de arco (22 V) e 2 ms de curto (3 V)
        fase = np.arange(n) % 50
        sig = {c: np.zeros(n) for c in CHANNELS}
        sig["U1"] = np.where(fase < 40, 22.0, 3.0)
        sig["I1"] = np.where(fase < 40, 150.0, 250.0)
        d = decode(encode(sig, cal), cal)
        h = transfer_histograms(d["U1"], d["I1"])
        checar("período sintético 10 ms", abs(h["T"].mean - 10.0) < 0.05, f"({h['T'].mean:.3f} ms)")
        checar("curto sintético 2 ms", abs(h["Tc"].mean - 2.0) < 0.05, f"({h['Tc'].mean:.3f} ms)")
        arquivos = ensaios_exemplo(argv, base)
        checar("ensaios de exemplo encontrados", arquivos, f"({len(arquivos)})")
        for arq in arquivos:
            try:
                checar(f"ensaio {arq.name}", True, resumo_ensaio(arq, np, read_aqi, read_aqm,
                                                                 transfer_histograms, window_stats, beads))
            except Exception as e:
                checar(f"ensaio {arq.name}", False, f"({type(e).__name__}: {e})")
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
    w = MainWindow(base, assets, cnf_path(base))
    w.show()
    if len(sys.argv) > 1 and sys.argv[1].lower().endswith(".aqi"):
        from saques.files import read_aqi
        sig, hdr = read_aqi(sys.argv[1])
        w.open_signals(sig, hdr, sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
