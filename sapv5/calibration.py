"""Leitura do SAPV4.CNF (calibração do hardware).

Chaves, seções e valores padrão extraídos do executável original (SAPV4.41Ds.exe,
rotina em 0x413BE0). O arquivo usa vírgula decimal e, às vezes, valores como ",0173".
Conversão de cada canal: valor = bruto * Angular + Linear.
"""
from __future__ import annotations

import configparser
from dataclasses import dataclass, field, fields
from pathlib import Path

# Padrões do executável original (usados quando a chave não existe no .CNF).
DEFAULTS = {
    "AngularU1": 0.0030518509, "LinearU1": 0.0,
    "AngularI1": 0.0183111056, "LinearI1": 0.0,
    "AngularVz1": 0.0030518509, "LinearVz1": 10.0,
    "AngularVa1": 4.577706569, "LinearVa1": 15.0,
    "AngularVaP1": 0.012, "AngularQz1": 3.33333333e-06,
    "AngularTa1": 0.0002, "AngularQm1": 0.002,
    "AngularU2": 0.0030518509, "LinearU2": 0.0,
    "AngularI2": 0.0183111056, "LinearI2": 0.0,
    "AngularVz2": 0.0030518509, "LinearVz2": 10.0,
    "AngularVa2": 4.577706569, "LinearVa2": 15.0,
    "AngularVaP2": 0.012, "AngularQz2": 3.33333333e-06,
    "AngularTa2": 0.0002, "AngularQm2": 0.002,
    "AngularUbat": 0.058823529, "LinearUbat": 7.5,
    "A2Vz1": 0.0, "A3Vz1": 0.0, "A4Vz1": 0.0,
    "A2Vz2": 0.0, "A3Vz2": 0.0, "A4Vz2": 0.0,
    "OffSet": 0,
    "U1min": 2.0, "I1min": 2.0, "Va1min": 0.2, "Vz1min": 0.2,
    "U2min": 2.0, "I2min": 2.0, "Va2min": 0.2, "Vz2min": 0.2,
    "IarcoMin": 20.0, "UbatMin": 11.8,
    "TipoSensorVazao": 0,
}


def _num(text: str) -> float:
    t = text.strip().replace(" ", "").replace(",", ".")
    if t.startswith("."):
        t = "0" + t
    return float(t)


@dataclass
class Calibration:
    values: dict = field(default_factory=lambda: dict(DEFAULTS))
    source: str = "padrões internos"

    def __getitem__(self, k: str) -> float:
        return self.values[k]

    @property
    def poly_flow(self) -> bool:
        return int(self.values["TipoSensorVazao"]) != 0

    @classmethod
    def load(cls, path: str | Path) -> "Calibration":
        p = Path(path)
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        cp.optionxform = str  # preserva maiúsculas
        cp.read_string(p.read_text(encoding="latin-1"))
        vals = dict(DEFAULTS)
        lower = {k.lower(): k for k in DEFAULTS}
        for sec in cp.sections():
            for k, v in cp.items(sec):
                key = lower.get(k.strip().lower())
                if key is None:
                    continue
                try:
                    vals[key] = _num(v)
                except ValueError:
                    pass
        return cls(vals, str(p))
