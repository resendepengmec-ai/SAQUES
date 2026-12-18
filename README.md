# SAQUES — Sistema de Aquisição de Energia de Soldagem

Aquisição e análise de tensão, corrente, velocidade de arame e vazão de gás na soldagem
(Windows 10/11). Sucessor do SAP V4.

Aplicação nova, compatível com o hardware e com os arquivos do SAP V4 (IMC Soldagem).

**Baixar para Windows 10/11 64 bits:** página de [Releases](https://github.com/resendepengmec-ai/SAQUES/releases)
— `SAQUES-Setup-win64.exe` (instalador) ou `SAQUES-portatil-win64.zip` (sem instalação).
Versão de teste: o hardware ainda não foi validado com esta aplicação. O executável não tem
assinatura digital; o SmartScreen pode avisar (confira o `SHA256SUMS.txt`).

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

## Empacotar e publicar
O GitHub Actions (`.github/workflows/release.yml`) roda os testes, gera o executável no Windows
(PyInstaller), testa o executável empacotado (`SAQUES.exe --autoteste exemplos`, todos os ensaios da pasta, com saída idêntica à do código-fonte),
compila o instalador (Inno Setup 6) e monta o zip portátil. Em cada push os arquivos ficam como
artefato do run; quando `saques/__init__.py` traz uma versão ainda sem Release, a própria
Action cria a tag `v<versão>` e publica a Release (sempre junto com o módulo web, ver `CLAUDE.md`).
Localmente, no Windows: `pyinstaller packaging/saques.spec --noconfirm` e
`iscc /DAppVer=1.0.0-rc1 /DAppNum=1.0.0 packaging\saques.iss`.

## Estrutura
- `saques/protocol.py`: decodificação dos quadros (8 × int16) e alinhamento
- `saques/device.py`: abertura do áudio USB (WASAPI exclusivo, depois WDM-KS, depois compartilhado, depois MME) e simulador
- `saques/acquire.py`: thread de aquisição, buffer de 600 s, médias, trigger e realinhamento
- `saques/files.py`: `.aqi`, `.aqm`, bloco "Informações", exportação TXT/CSV
- `saques/analysis.py`: médias/eficazes, cordões, histogramas
- `saques/transferencia.py`: caracterização automática do modo de transferência
- `saques/calibrar.py`: calibração dos sensores pelo bruto (ajustes CC e CA, gravação do SAPV4.CNF)
- `saques/ui/main_window.py`: interface; `saques/ui/aba_transferencia.py`: aba Transferência;
  `saques/ui/aba_calibracao.py`: aba Calibração

## Calibração dos sensores
Aba **Calibração** (e página `calibracao.html` na versão web, mesmo cálculo em `js/calibrar.js`).
Com a aquisição ligada, o usuário escolhe grandeza e entrada, aplica um valor conhecido, digita a
referência e clica em **Confirmar ponto**; cada ponto usa os últimos 2 s do bruto. Com 3 pontos ou mais:
- tensão (fonte CC), vazão e velocidade do arame: reta referência × média do bruto;
- corrente (CA 60 Hz, alicate true RMS): RMS² do bruto = a·I² + b, Angular = ±1/√a com a polaridade do
  CNF atual (opção de inverter), Linear = −Angular × média do bruto.

**Onde fica o SAPV4.CNF.** No executável instalado, na pasta da instalação (`%LOCALAPPDATA%\Programs\SAQUES`
na instalação padrão, só para o usuário). O instalador nunca sobrescreve nem remove esse arquivo; ao atualizar
uma versão antiga, leva o `Documentos\SAQUES\SAPV4.CNF` para lá. Se o programa foi instalado para todos os
usuários (Arquivos de Programas), a gravação pede outro local. Na versão portátil, o arquivo fica em
`dados\`. Cada gravação deixa `SAPV4.CNF.bak-<data>` ao lado e um registro `calibracao_<canal>_<data>.csv`
na pasta de dados.

## Caracterização automática da transferência metálica
Aba **Transferência**. Classificador determinístico e explicável (sem aprendizado de máquina), por janela
de 1 s e por fonte. Cada janela recebe um modo, a frase com os números que decidiram e as medidas;
o ensaio recebe o modo predominante (mais de 70 % das janelas com arco) ou "sem predominância".
Ao vivo, o último 1 s é classificado uma vez por segundo e o rótulo só troca após 3 janelas iguais.

**Medidas por janela:** Fcc (% do tempo em curto; curto = |U| < 10 V por 2 amostras ou mais),
curtos por segundo, desvio padrão relativo da corrente (DP), fração de amostras com I < −20 A e
I > +20 A, P95/P10 de |I|, pulsos por segundo (subidas de |I| com histerese), variação local do período
dos pulsos, fração dos pulsos ligados a curto (3 ms antes a 1 ms depois) e IVcc = CV(Tc) + CV(Ta).

**Regra (a primeira que valer decide; medida indefinida não satisfaz nenhuma):**
1. média de |U| < 5 V ou média de |I| < 20 A → sem arco;
2. as duas polaridades em mais de 5 % das amostras → corrente alternada;
3. P95/P10 ≥ 2, ≥ 20 pulsos/s, menos de 50 % dos pulsos ligados a curto e variação local do período < 10 % → pulsado;
4. Fcc > 3 % e pelo menos 50 % dos pulsos ligados a curto → curto-circuito;
5. ≥ 1 curto/s → misto;
6. P95/P10 ≥ 2 → indeterminado;
7. sem limiar X → sem curto-circuito ("globular ou goticular: exige calibração");
8. com X: DP > X → globular; senão → goticular.

Fcc de 3 % e a lógica do limiar X vêm de Resende (2007). X depende de arame, gás e fonte e **não tem
valor padrão**: o usuário informa. Os demais limiares são escolha de protótipo, ajustados nos mesmos
11 ensaios de exemplo, o que não prova generalização (todos em `Parametros`, com a origem comentada).

**Limites:**
- em pulsado e corrente alternada o rótulo descreve a forma de onda imposta pela fonte, não "uma gota por pulso";
- o sinal elétrico não mede diâmetro de gota nem distingue submodos: a confirmação exige filmagem de alta velocidade;
- só vale para MIG/MAG: marque "outro processo (não classificar)" para plasma, TIG etc.;
- **globular, goticular e misto não têm ensaio real** entre os exemplos: foram testados só com sinais sintéticos e
  não estão validados;
- os histogramas do SAP V4 não mudam; Vm/Dm só aparecem em curto-circuito, e em pulsado, CA e sem curto a aba
  Histogramas avisa que T, Tc e Ta não representam transferências;
- o resultado não é gravado no `.aqi` (formato compatível com o SAP V4).

Modo predominante nos exemplos (trecho com arco, sem 0,5 s em cada ponta): curto-circuito em CCC_raiz (fonte 2),
CCI309, SST e cc1; pulsado em PulsadoER70, t4, Duplo_Arame (fonte 2 com 1 janela "misto" em 7) e plasma_mig3ok
(fonte 1); corrente alternada em MIG_AC_AL e MIG_AC_INCONEL. O rótulo do t4 vem da inspeção da forma de onda.

### Referências do critério
- RESENDE, A. *Mapeamento paramétrico da soldagem GMAW com arames de aço inoxidável ferrítico e austenítico*.
  2007. Dissertação (Mestrado) – Universidade Federal de Minas Gerais, Belo Horizonte, 2007.
- REZENDE, G. M. C. *et al*. Avaliação de uma metodologia para seleção de parâmetros em soldagem MIG/MAG por
  curto-circuito. *In*: CONGRESSO NACIONAL DE ENGENHARIA MECÂNICA, 6., 2010, Campina Grande. *Anais* [...]. 2010.
- IMC SOLDAGEM. *SAP – V4 + V4Ti + V4CTi*: manual do sistema. 4. ed. [*S. l.*]: IMC Soldagem, 2014. Item 2.2.

As duas primeiras referências vêm da especificação da tarefa; o link e o DOI não foram conferidos.
