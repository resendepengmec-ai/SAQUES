# SAQUES — regras do repositório

Este repositório (aplicação Windows) é separado do LabForce NUPEF, que hospeda a versão web
em `resendepengmec-ai/labforce-nupef`, pasta `saques/`. As duas versões são um só produto.

## Toda atualização contempla o .exe e a versão web
1. Mudou cálculo, formato de arquivo, calibração ou protocolo aqui? Faça a mesma mudança em
   `labforce-nupef/saques/js/nucleo.js` / `analise.js` e regenere as referências:
   `SAQUES_REPO=/caminho/SAQUES python3 labforce-nupef/saques/testes/gerar_referencias.py`.
2. Versão única nos dois lados: `saques/__init__.py` (`__version__`) e
   `labforce-nupef/saques/js/analise.js` (`VERSAO`). O módulo web baixa o instalador de
   `releases/download/v<VERSAO>/SAQUES-Setup-win64.exe`, então a tag tem de existir.
3. Ordem de publicação: testes aqui (`python -m pytest -q tests`) → subir `__version__` → push
   na main (o Actions gera o .exe, testa, cria a tag `v<versão>` e a Release) → conferir a Release → só então o push do LabForce com a nova `VERSAO`
   (`npm test` lá).
4. Versão com hífen (`1.0.0-rc1`) sai como pré-release. Enquanto o hardware não for validado
   com esta aplicação, mantenha o sufixo `-rcN`.

## Compatibilidade que não muda
Nomes "SAP V4", "SAPV4.CNF" e o nome do dispositivo USB "IMC ENG. SAPV4." vêm do equipamento.

## Commits
Conventional Commits em português; push na main com versão nova publica a Release; sem versão nova, só gera artefatos de teste.
