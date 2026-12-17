"""Diagnóstico: lista APIs e dispositivos de áudio vistos pelo PortAudio e tenta abrir o SAQUES.
Grava o resultado em dispositivos.txt na pasta de dados (para enviar ao suporte)."""
import os
import platform
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

out_dir = Path(os.environ.get("SAQUES_DATA", "."))
out_dir.mkdir(parents=True, exist_ok=True)
lines = [f"SAQUES — diagnóstico  {time.strftime('%Y-%m-%d %H:%M:%S')}",
         f"Windows: {platform.platform()}  Python {platform.python_version()}", ""]
try:
    import numpy as np
    import sounddevice as sd
    from saques import FS, WORDS_PER_FRAME
    from saques.calibration import Calibration
    from saques.device import AudioSource, list_input_devices, candidates
    from saques.protocol import battery_voltage, decode, find_alignment

    lines.append(f"PortAudio: {sd.get_portaudio_version()[1]}")
    for i, h in enumerate(sd.query_hostapis()):
        lines.append(f"  API {i}: {h['name']}")
    lines.append("")
    lines.append(str(sd.query_devices()))
    lines.append("")
    devs = list_input_devices()
    cands = candidates(devs)
    lines.append(f"Candidatos SAQUES: {len(cands)}")
    cnf = out_dir / "SAPV4.CNF"
    cal = Calibration.load(cnf) if cnf.exists() else Calibration()
    lines.append(f"Calibração: {cal.source}")
    for dev, excl in cands:
        src = AudioSource(dev, excl)
        tag = f"{dev.label()} {'EXCLUSIVO' if excl else ''}"
        try:
            src.start()
            t0 = time.time()
            time.sleep(3.0)
            src.stop()
            dt = time.time() - t0
            chunks = []
            while not src.q.empty():
                chunks.append(src.q.get_nowait())
            w = np.concatenate(chunks) if chunks else np.zeros(0, np.int16)
            off, conf = find_alignment(w, cal) if len(w) > 4000 else (0, 0.0)
            d = decode(w[off:], cal) if len(w) > 4000 else None
            rate = len(w) / WORDS_PER_FRAME / dt
            lines.append(f"OK   {tag}: {src.description}; {len(w)} palavras em {dt:.1f} s "
                         f"= {rate:.0f} quadros/s (esperado {FS}); alinhamento {off} conf {conf:.2f}; "
                         f"bateria {battery_voltage(d['_ubat_raw'], cal) if d else float('nan'):.2f} V; "
                         f"sobrecargas {src.overflows}")
            raw = out_dir / f"teste_{dev.hostapi.replace(' ', '_')}_{'excl' if excl else 'comp'}.saqraw"
            raw.write_bytes(w.astype(np.int16).tobytes())
            lines.append(f"     fluxo bruto salvo em {raw.name}")
        except Exception as e:
            lines.append(f"FALHA {tag}: {e}")
except Exception as e:
    import traceback
    lines.append("ERRO: " + "".join(traceback.format_exception(e)))

text = "\n".join(lines)
print(text)
(out_dir / "dispositivos.txt").write_text(text, encoding="utf-8")
print(f"\nResultado salvo em {out_dir / 'dispositivos.txt'}")
