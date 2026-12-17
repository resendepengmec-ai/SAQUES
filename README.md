# SAP V5 — aquisição de dados de soldagem (hardware SAP V4, Windows 10/11)

Aplicação nova, compatível com o hardware e com os arquivos do SAP V4 (IMC Soldagem).
O relatório completo de engenharia reversa está em `docs/relatorio/index.html`.

## Rodar (desenvolvimento)
```bash
pip install -r requirements.txt
python main.py            # ou: python main.py ensaio.aqi
```
Copie o `SAPV4.CNF` da maleta para a pasta de dados (em dev, a pasta do `main.py`;
instalado, `Documentos\SAPV5`).

## Testes
```bash
python -m pytest -q tests
```
Os testes com ensaios reais usam a pasta `ensaios_de_soldagem` do pacote original do SAP V4,
que não é versionada. Aponte para ela com `SAPV5_ENSAIOS=/caminho/ensaios_de_soldagem`;
sem ela, esses testes são pulados.

## Empacotar (no Windows 10/11 x64), só depois de aprovado o relatório
```bash
pyinstaller packaging/sapv5.spec --noconfirm
```
Depois compile `packaging/sapv5.iss` no Inno Setup 6.

## Estrutura
- `sapv5/protocol.py`: decodificação dos quadros (8 × int16) e alinhamento
- `sapv5/device.py`: abertura do áudio USB (WASAPI exclusivo, depois WDM-KS, depois compartilhado, depois MME) e simulador
- `sapv5/acquire.py`: thread de aquisição, buffer de 600 s, médias, trigger e realinhamento
- `sapv5/files.py`: `.aqi`, `.aqm`, bloco "Informações", exportação TXT/CSV
- `sapv5/analysis.py`: médias/eficazes, cordões, histogramas
- `sapv5/ui/main_window.py`: interface
