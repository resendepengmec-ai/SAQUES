# SAQUES — Sistema de Aquisição de Energia de Soldagem

Aquisição e análise de tensão, corrente, velocidade de arame e vazão de gás na soldagem
(Windows 10/11). Sucessor do SAP V4.

Aplicação nova, compatível com o hardware e com os arquivos do SAP V4 (IMC Soldagem).

**Versão web:** módulo SAQUES do LabForce NUPEF, com os ensaios de exemplo e a aquisição pela USB
no navegador: <https://resendepengmec-ai.github.io/labforce-nupef/saques/>
(código em [resendepengmec-ai/labforce-nupef](https://github.com/resendepengmec-ai/labforce-nupef/tree/main/saques)).
O relatório completo de engenharia reversa está em `docs/relatorio/index.html`.

## Rodar (desenvolvimento)
```bash
pip install -r requirements.txt
python main.py            # ou: python main.py ensaio.aqi
```
Copie o `SAPV4.CNF` da maleta para a pasta de dados (em dev, a pasta do `main.py`;
instalado, `Documentos\SAQUES`).

## Testes
```bash
python -m pytest -q tests
```
Os testes com ensaios reais usam a pasta `exemplos/` (11 ensaios do SAP V4: curto-circuito,
pulsado, duplo arame, MIG CA, plasma-MIG e um arquivo de médias `.aqm`). Outra pasta pode ser
indicada com `SAQUES_ENSAIOS=/caminho`.

## Empacotar (no Windows 10/11 x64), só depois de aprovado o relatório
```bash
pyinstaller packaging/saques.spec --noconfirm
```
Depois compile `packaging/saques.iss` no Inno Setup 6.

## Estrutura
- `saques/protocol.py`: decodificação dos quadros (8 × int16) e alinhamento
- `saques/device.py`: abertura do áudio USB (WASAPI exclusivo, depois WDM-KS, depois compartilhado, depois MME) e simulador
- `saques/acquire.py`: thread de aquisição, buffer de 600 s, médias, trigger e realinhamento
- `saques/files.py`: `.aqi`, `.aqm`, bloco "Informações", exportação TXT/CSV
- `saques/analysis.py`: médias/eficazes, cordões, histogramas
- `saques/ui/main_window.py`: interface
