# Interface Tradutores

Aplicação desktop em Python para simplificar o fluxo de exportação/importação de textos de jogos Ren'Py, RPGM e Unity.

## Interface PySide6

O aplicativo Tkinter continua disponível como referência durante a validação. A interface PySide6 inclui os fluxos básicos das três engines, seleção de tabelas Unity e o fluxo automático com Ollama. RPG Maker e Unity ainda precisam ser validados com jogos reais antes de considerar concluída a substituição. O Buzz permanece somente na interface antiga.

```bash
python qt_preview.py
```

Para gerar o executável isolado do preview no Windows:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_windows_qt_preview.ps1 -Clean
```

O resultado fica em `dist-preview\InterfaceTradutoresPreview\InterfaceTradutoresPreview.exe` e não substitui o executável estável.

## Como executar

```bash
pip install -r requirements-build.txt
python qt_preview.py
```

Para executar a interface antiga durante a transição, use `python app.py`.

## Dependências opcionais / runtime (modo Python)

Para habilitar drag-and-drop e leitura de bundles Unity:

```bash
pip install tkinterdnd2 UnityPy
```

Sem essa dependência, o app continua funcionando normalmente pelo botão de seleção.

Para habilitar tradução local automática, instale e execute o Ollama no host.
O app usa o endpoint local padrão: `http://127.0.0.1:11434`.

## Onde os arquivos de trabalho ficam

- PySide6 em Python ou `.exe`: `%LOCALAPPDATA%\InterfaceTradutores\workspace` no Windows
- Interface antiga em Python (desenvolvimento): `workspace/` na pasta do projeto
- Execução em `.exe` (empacotado): `%LOCALAPPDATA%\InterfaceTradutores\workspace`
- Execução empacotada no Linux: `${XDG_DATA_HOME:-~/.local/share}/InterfaceTradutores/workspace`

## Build de EXE (Windows / onedir)

1. Abra PowerShell na raiz do projeto
2. Rode:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_windows.ps1 -Clean
```

O script instala as dependências de build, incluindo PyInstaller e PySide6, no Python ativo. O build principal utiliza a interface PySide6.

Saída esperada:

```text
dist\InterfaceTradutores\InterfaceTradutores.exe
```

Para executar o app distribuído, rode o `InterfaceTradutores.exe` dentro da pasta `dist\InterfaceTradutores`.

## Build Linux (onedir)

1. Abra o terminal na raiz do projeto
2. Rode:

```bash
./scripts/build_linux.sh --clean
```

Saída esperada:

```text
dist/InterfaceTradutores/InterfaceTradutores
```

Para executar o app distribuído no Linux, rode o binário `InterfaceTradutores` dentro da pasta `dist/InterfaceTradutores`.

## Fluxo no app

1. Em **Projeto**, escolher a engine (`Ren'Py`, `RPGM` ou `Unity`) e selecionar ou arrastar a pasta do jogo.
2. No Ren'Py, preparar o jogo e gerar os arquivos de tradução pelo launcher, quando necessário.
3. Em **Exportar**, gerar o TXT e traduzi-lo externamente ou com Ollama.
4. Em **Importar**, selecionar o TXT traduzido, revisar as opções e importar.

Na Visão geral, a biblioteca permite adicionar pastas de jogos, alternar entre grade e lista e atualizar a busca. O duplo clique tenta abrir o jogo.

Na tela **Tradução automática** existe a opção **Exportar + traduzir + importar automaticamente**.
Ela traduz o TXT exportado localmente via Ollama, salva uma cópia traduzida no workspace e então roda a importação normal.
Se a tradução local falhar (serviço offline, timeout, cancelamento), o app mantém o TXT exportado pronto para o fluxo manual.

Na tela **Tradução automática**, a seleção de tradutor oferece Ollama ou **Google não oficial (experimental)**, somente para TXT Ren'Py. Ele envia falas pela internet a um serviço não oficial, sem chave de API; funcionamento, limites e privacidade não são garantidos. Antes de enviar, o aplicativo pede confirmação. O serviço pode bloquear requisições ou parar de funcionar sem aviso; não há tentativa de contornar bloqueios. O Ollama e a tradução manual continuam disponíveis.

O Google experimental agrupa até oito falas por solicitação e processa até três lotes simultâneos. Falas protegidas idênticas são reutilizadas durante a mesma execução. Os identificadores e placeholders de cada lote são conferidos; se a resposta for ambígua, o lote é refeito fala por fala. Limites de acesso e erros de rede não são contornados. O resultado informa tempo, requisições, repetições reaproveitadas e lotes refeitos.

O TXT original permanece intacto e o resultado é salvo como `all_translations.google_ptbr.txt` apenas ao concluir. Em caso de cancelamento ou erro, um arquivo `.checkpoint.json` no workspace guarda o progresso, incluindo texto das falas, para retomá-lo com o mesmo TXT. Se o TXT mudar ou o progresso estiver inválido, o app oferece apagar somente esse progresso e começar novamente, após confirmação. O app verifica marcadores e placeholders, mas não garante a qualidade da tradução. Falas com mais de 4.000 caracteres exigem tradução manual nesta versão.

### Memória de tradução Ren'Py

Por padrão, a opção **Reaproveitar traduções anteriores (Ren'Py)** fica ativada na tela Exportar.

- Na primeira exportação de um jogo, todas as falas são incluídas no TXT.
- Após uma importação bem-sucedida, o app salva as traduções em `%LOCALAPPDATA%\InterfaceTradutores\translation_memory\renpy`.
- Em versões novas do mesmo jogo, falas com o texto original idêntico são reaproveitadas automaticamente; o TXT contém somente falas novas ou alteradas.
- A importação combina as traduções reaproveitadas com as novas e atualiza a memória ao finalizar.
- Se não houver fala nova, o fluxo automático pula a tradução local e importa diretamente a partir da memória.
- O arquivo interno `renpy_export_plan.json`, no workspace Ren'Py, mantém a sequência completa necessária para a importação. Não edite ou remova esse arquivo entre exportar e importar.
- A tela **Memórias Ren'Py** lista as memórias salvas com quantidade de falas, datas e tamanho. Ela permite abrir o JSON, abrir a pasta, salvar uma cópia ou excluir uma memória específica. A exclusão não altera os arquivos do jogo.

O reaproveitamento usa correspondência exata do texto original protegido. Uma fala que o desenvolvedor alterou é tratada como nova, mesmo que a alteração seja pequena.

Após exportar, o resumo mostra o total, as falas reaproveitadas, as novas ou alteradas e os arquivos com mais falas pendentes. Não é possível distinguir com segurança falas novas de alteradas, por isso elas aparecem juntas. No fluxo automático é possível interromper antes da tradução ou importação.

Na tela Exportar, **Escolher pastas Ren'Py a ignorar** permite marcar pastas dentro de `game/tl/<idioma>`. As subpastas também são ignoradas, sem excluir arquivos, e a escolha é lembrada pelo nome normalizado do jogo para uso em novas versões. Jogos diferentes com o mesmo nome normalizado podem compartilhar essa preferência, então confira a lista antes de exportar. O filtro reduz o texto a traduzir, mas não garante acelerar o carregamento do jogo.

Na importação Ren'Py, o backup é ativado por padrão e sua escolha fica salva. O app prepara arquivos temporários e confere o plano, as falas e os placeholders antes de substituir os arquivos; se o projeto mudou após a exportação, exporte novamente. O resumo por arquivo fica em `renpy_import_report.json` no workspace, junto ao log detalhado `renpy_import_log.txt`. A validação não substitui a compilação do Ren'Py. As substituições são individuais: uma falha durante essa etapa pode deixar alterações parciais, e a mensagem informa os arquivos já substituídos e o caminho do backup, quando ativado.

As falas geradas também são verificadas quanto a aspas, quebras de linha e caracteres de controle inválidos. Aspas internas corrigidas automaticamente são registradas como aviso para revisão; a validação não consegue garantir que a tradução preserve o sentido ou que todo código do jogo compile.

Antes de importar, a revisão apresenta avisos sobre aspas, possíveis repetições do original, falas aparentemente vazias ou desproporcionais e texto igual ao original. São indícios sujeitos a falsos positivos; a revisão não altera o TXT. A tabela mostra até 500 ocorrências, com o total indicado.

Na tela Importar, **Backups Ren'Py** lista os backups identificados para o caminho do projeto, mostra os arquivos e cria uma nova cópia antes de restaurar. Por segurança, backups anteriores a esta funcionalidade, sem identificação do projeto, não são restaurados automaticamente. A restauração não reverte a memória de tradução. **Histórico Ren'Py** registra as operações posteriores à atualização; dê dois cliques em uma linha para ver os detalhes. O histórico usa o nome normalizado do jogo, portanto confira o caminho para distinguir jogos com nomes semelhantes.

O botão opcional **Verificar projeto com SDK** executa o Lint do Ren'Py compatível sobre o projeto atual, após confirmação, e salva um relatório no workspace. O SDK pode executar código do jogo e modificar arquivos; use apenas com jogos confiáveis. Essa verificação não testa uma cópia antes da substituição, não substitui o teste do jogo e pode ser cancelada.

A memória também registra o caminho do projeto e os nomes normalizados dos executáveis encontrados. Se outro projeto gerar a mesma chave de memória, mas tiver executáveis diferentes, o aplicativo pede confirmação antes de reutilizá-la. Memórias antigas continuam funcionando e recebem essas informações após uma importação. A verificação é um alerta: nomes de executáveis podem mudar entre versões ou ser compartilhados por jogos diferentes.

Na tela Exportar há opções para dividir/juntar TXT grande:
- **Dividir TXT gerado**: cria `parte_00.txt`, `parte_01.txt`, ... em `Downloads`.
- Na divisão, o app também grava `parte_manifest.json` para validar segurança da junção.
- **Juntar partes traduzidas**: lê `parte_*.txt` (incluindo variantes como `parte_00.en.pt.txt`), valida manifesto/ordem/partes faltantes e sobrescreve o TXT da engine no workspace (`all_translations.txt`, `rpgm_translations.txt` ou `unity_translations.txt`).
- Por padrão, após juntar com sucesso, as partes usadas são removidas automaticamente. Você pode marcar **Manter partes após juntar** para preservar os arquivos.

## Buzz Automático (legendas)

Esta seção descreve a interface antiga (`python app.py`); o Buzz ainda não está disponível na interface PySide6.

O app pode automatizar legendagem com Buzz sem precisar operar a interface manualmente.
Para isso, selecione o modo **Buzz (Legendas de Vídeo)** na etapa 1.

- Detecção: usa `flatpak` e o app `io.github.chidiwilliams.Buzz`.
- Ação: executa `flatpak run --command=buzz io.github.chidiwilliams.Buzz add ...`.
- Padrão configurado:
  - tipo: `fasterwhisper`
  - modelo: `large-v3-turbo`
  - tarefa: `transcribe`
  - saída: `SRT`
  - pasta de saída: mesma pasta do vídeo

No painel “Preparação Buzz (legendas)” você pode:

- Selecionar vídeo/áudio;
- Ajustar tipo de modelo, modelo, tarefa, idioma e extração de fala;
- Escolher formatos de saída (`SRT`, `VTT`, `TXT`);
- Definir pasta fixa de saída (ou manter mesma pasta do vídeo);
- Clicar em **Gerar legenda (Buzz)** e confirmar a execução.
- Clicar em **Gerar e traduzir legenda** para traduzir localmente a legenda gerada via Ollama e salvar uma cópia ao lado do arquivo original.

As preferências ficam salvas no mesmo arquivo de configurações do app.

### Observações e troubleshooting

- Na primeira execução de um modelo, o Buzz pode demorar para baixar/carregar os arquivos.
- A tarefa `translate` no fluxo Whisper geralmente produz saída em inglês.
- Se o app mostrar que o Buzz não está disponível:
  - verifique `flatpak --version`;
  - instale o Buzz: `flatpak install flathub io.github.chidiwilliams.Buzz`.

## Suporte Unity (V1 offline)

No Unity, o app trabalha em modo offline (sem API/runtime):

- A entrada esperada é a raiz do jogo.
- O app resolve automaticamente a pasta `*_Data`.
- Exporta/importa apenas arquivos textuais suportados: `.json`, `.csv`, `.tsv`, `.txt`, `.xml`, `.yml`, `.yaml`.
- Ignora arquivos binários e técnicos (ex.: `.assets`, `.bundle`, `.dll`, `.exe`, `.meta`, `.manifest`).

Artefatos no workspace da engine Unity:

- `unity_translations.txt`
- `unity_placeholders.txt`
- `unity_mapa_arquivos.json`
- `unity_import_log.txt`

Limitações desta fase:

- Não altera conteúdos binários Unity (`.assets`, bundles, IL2CPP dump etc.).
- Overlay Unity ficou fora do escopo neste V1.

## Unity V1.1 (tables de idioma)

No Unity com Addressables (`StreamingAssets/aa`), o app pode detectar bundles de table de idioma.

- Na etapa 2 (Unity), use **Detectar tables de idioma**.
- Se houver múltiplas tables, selecione a desejada e clique em **Usar seleção para export/import**.
- A seleção vale para o projeto atual (sessão/configuração).
- Se nenhuma table for selecionada, o export/import Unity usa apenas arquivos textuais comuns.

## Preparação Ren'Py (V1.2)

Esta seção descreve também recursos da interface antiga, alguns ainda não migrados para PySide6.

Na etapa 2, quando a engine selecionada é Ren'Py, existe um painel extra de preparação:

- `Detectar versão`: tenta encontrar a versão lendo `renpy/version.py`, `renpy/__init__.py` e `log.txt`.
- `Executar UnRen`: ao selecionar a pasta do UnRen, o app executa `UnRen-forall.bat` diretamente nessa pasta e passa a pasta do jogo como argumento. No Linux, scripts `.bat` usam Wine quando disponível. Caso seja selecionado apenas um script avulso, o app usa uma cópia temporária na raiz do jogo por compatibilidade.
- `Reverificar launchers`: procura versões em uma pasta configurada no padrão `renpy-<versão>-sdk`, com `renpy.exe` (Windows) ou `renpy.sh` (Linux) na raiz.
- `Abrir launcher`: abre o launcher compatível com a versão detectada (mesmo `major.minor`, patch mais próximo).
- `Selecionar launcher manual`: fallback quando não há compatível automático.

Após importar no Ren'Py, o app tenta copiar `force_language.rpy` para `...\game\force_language.rpy`.

Na exportação Ren'Py, arquivos de tradução como `common.rpy`, `options.rpy` e `screens.rpy` também são processados. Tags e placeholders técnicos, por exemplo `{#weekday}`, são protegidos e restaurados na importação para preservar o funcionamento do jogo.

Observação de segurança:

- Se você selecionar a raiz do jogo (com `game/` e `renpy/`), o export/import processa apenas `game/tl/portuguese` e não altera `game/*.rpy` nem `renpy/common`.

As configurações persistentes ficam em:

- `%LOCALAPPDATA%\InterfaceTradutores\settings.json`
- Linux: `${XDG_DATA_HOME:-~/.local/share}/InterfaceTradutores/settings.json`

## Scripts legados (compatibilidade)

Os scripts continuam executáveis diretamente, agora usando o núcleo novo:

- `exportador_unificado.py` (Ren'Py export)
- `importador_unificado.py` (Ren'Py import)
- `extrator_rpgm.py` (RPGM export)
- `importador_rpgm.py` (RPGM import)

Esses scripts mantêm o comportamento de abrir diálogo de pasta e usar a pasta atual como workspace.
