"""SAQUES — Sistema de Aquisição de Energia de Soldagem. Compatível com o hardware e os arquivos do SAP V4 (IMC), em Windows 10/11."""

__version__ = "1.0.0-rc1"

# Taxa de quadros do hardware: 5000 quadros/s (confirmada pelo ripple de 360 Hz
# nos ensaios gravados). Cada quadro tem 8 palavras int16 = 16 bytes.
FS = 5000
WORDS_PER_FRAME = 8
