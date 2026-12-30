# Interface Tradutores

Aplicação desktop em Python para simplificar o fluxo de exportação/importação de textos de jogos Ren'Py, RPGM e Unity.

## Interface Atual

A interface PySide6 é a interface usada pelos builds descritos abaixo. Ela inclui os fluxos de Ren'Py, RPG Maker e Unity, além da tradução automática com Ollama ou Google não oficial. RPG Maker e Unity precisam de mais validação com jogos reais; o fluxo Ren'Py é o mais testado.

O código da interface Tkinter anterior continua disponível em `app.py`. O fluxo Buzz permanece apenas nessa interface antiga e depende de Flatpak no Linux.

```bash
python qt_preview.py
```

Para gerar o executável com o nome histórico `Preview` no Windows:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_windows_qt_preview.ps1 -Clean
```

O resultado fica em `dist-preview\InterfaceTradutoresPreview\InterfaceTradutoresPreview.exe`. Esse build usa a mesma interface PySide6 do build principal, mas é gerado em outra pasta e não atualiza automaticamente `dist\InterfaceTradutores`. Seu arquivo de dependências mínimo não instala UnityPy; para incluir suporte a bundles Unity, instale UnityPy no ambiente antes de gerar o executável.

## Como executar

```bash
pip install -r requirements-build.txt
python qt_preview.py
```

Para executar a interface antiga, use `python app.py`.

## Dependências opcionais / runtime (modo Python)

O arrastar e soltar da interface PySide6 usa o próprio Qt. Para leitura de tabelas de idioma em bundles Unity no modo Python, instale também:

```bash
pip install UnityPy
```

Sem UnityPy, a leitura de bundles não fica disponível. A dependência `tkinterdnd2` é opcional para arrastar e soltar na interface Tkinter antiga.

Para habilitar tradução local automática, instale e execute o Ollama no host.
O app usa o endpoint local padrão: `http://127.0.0.1:11434`.

## Onde os arquivos de trabalho ficam

- PySide6 no Windows, em Python ou `.exe`: `%LOCALAPPDATA%\InterfaceTradutores\workspace`.
- PySide6 no Linux: `${XDG_DATA_HOME:-~/.local/share}/InterfaceTradutores/workspace`.
- PySide6 no macOS: `~/Library/Application Support/InterfaceTradutores/workspace`.
- A interface Tkinter antiga usa `workspace/` na pasta do projeto quando executada em Python; empacotada, usa o diretório de dados do usuário.
- Na interface atual, as preferências são armazenadas pelo `QSettings`, no local apropriado ao sistema operacional. O `settings.json` da seção Buzz pertence à interface antiga.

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
3. Em **Exportar**, gerar o TXT. Se desejar, dividi-lo em partes para tradução externa.
4. Em **Tradução automática**, traduzir o TXT exportado com o serviço escolhido; alternativamente, traduzi-lo fora do app.
5. Em **Importar**, selecionar o TXT traduzido, revisar os avisos e as opções, e importar.

O nome oficial do jogo não entra na tradução quando seu campo é identificável. No Ren'Py, o app protege o título mesmo com a memória desligada e restaura o original na próxima importação. Créditos, diálogos e nomes de itens continuam traduzíveis. Para novas engines, preserve os campos de título no adaptador de extração e de importação, sem tentar adivinhar o título a partir de texto solto.

Na Visão geral, a biblioteca permite adicionar pastas de jogos, alternar entre grade e lista e atualizar a busca. O duplo clique tenta abrir o jogo.

Nos jogos RPG Maker, a biblioteca mostra a geração e, quando identificável, a versão da engine (por exemplo, `RPGM MZ 1.10.0`). Para MV/MZ, o app trabalha com os JSON do jogo. Também reconhece pacotes que guardam o jogo web em `Files`, com `index.html`, o script da engine em `Files/js` e `System.json` em `Files/data`. Selecione a pasta principal para manter o executável disponível. **Instalar overlay de diálogo RPG Maker** é opcional e vem desmarcado. Se uma exportação antiga não passar na validação de quantidade ou placeholders, gere um TXT novo antes de importar.

**XP, VX e VX Ace** compartilham com MV/MZ o fluxo de exportação, Argos offline, memória, revisão, backups e relatórios. O suporte é experimental e exige dados soltos: `Data/System.rxdata` (XP), `Data/System.rvdata` (VX) ou `Data/System.rvdata2` (VX Ace), sem pacote fechado. Feche o jogo e o editor antes de gravar. O backup é obrigatório, e imagens e saves ficam intactos.

Para XP, VX e VX Ace, a quebra automática só acrescenta linhas quando há espaço na caixa de diálogo sem deslocar escolhas. O relatório aponta falas que precisam de conferência no jogo. **Incluir rótulos Ruby reconhecidos** é opcional e não traduz scripts inteiros. **Instalar overlay Ruby** é opcional: no jogo, use **F6** para abrir ou fechar o painel e **F7** para ajustar a fonte enquanto o painel estiver aberto. Para desfazer, use **Remover overlay Ruby** na tela Importar. MV/MZ continuam usando o overlay e os plugins JavaScript.

O fluxo RPG Maker no app exporta diálogos, escolhas, campos conhecidos de banco de dados e os termos padrão de interface de `System.json`. Layouts reconhecidos de plugins também podem fornecer textos de menus, documentos e avisos, sem reescrever scripts por heurística. Em Futagenic, o leitor usa a tradução sem alterar o texto que identifica os documentos nos saves; a galeria pode continuar mostrando o texto original arquivado. Importações que modificam plugins geram backup. Use o TXT manualmente ou escolha **Argos** para traduzir inglês → PT-BR offline, com progresso retomável. O app verifica se os arquivos de origem continuam iguais aos da exportação antes de aplicar.

Após exportar, **Ver cobertura da exportação** mostra por arquivo o que entrou no TXT, veio da memória ou ficou de fora. Plugins sem campos reconhecidos são listados, mas o app não estima quantos textos contêm. Em **Importar → Ver relatório da importação**, confira por arquivo os textos conferidos, alterados, reaproveitados e os avisos. Os últimos relatórios são salvos em JSON no workspace RPG Maker.

O reconhecimento geral de comandos MZ lê as declarações `@command`, `@arg` e `@type` nos arquivos locais dos plugins, sem executar JavaScript. Inclui campos de exibição reconhecíveis e suporta notas JSON, listas e estruturas declaradas. Com **Incluir textos de plugins compatíveis**, também pode extrair rótulos de configuração declarados com `@param`. Arquivos, IDs, título do jogo, comandos MV sem esquema e lógica não reconhecida ficam intactos. A cobertura distingue textos reconhecidos pelo esquema de comandos sem campos reconhecidos; isso não equivale a uma contagem de textos faltantes.

**Revisão RPG Maker:** no modo **Antes de importar**, revise a exportação ativa com busca, regex, substituição, contexto e linha do TXT. Mantenha os marcadores `[PLACEHOLDER_N]` em ordem. Se faltar um código, o aviso informa o marcador e seu valor original. Textos reaproveitados da memória são somente leitura nesse modo. Se editar o próprio TXT exportado, o editor salva numa cópia. A revisão não é obrigatória para um TXT válido.

O modo **No jogo** permite corrigir diretamente diálogos, escolhas, termos padrão e rótulos de plugins compatíveis. Feche o jogo antes de salvar e reabra após a edição. O app valida os códigos, sincroniza o texto da escolha com seu ramo quando o vínculo é reconhecido, cria backup dos arquivos alterados e bloqueia gravações se algum deles mudou fora do editor. O original aparece quando há uma referência de importação registrada para aquele arquivo; jogos já traduzidos também podem ser editados, mas sem inventar um original. **Atualizar memória** é opcional e só se aplica a correções com referência confiável e sem conflito com uma tradução já registrada.

Se o jogo já estava traduzido, use **Revisão RPG Maker → No jogo → Vincular original…**. Selecione uma cópia limpa ou backup anterior à tradução, da mesma versão. O app só mostra originais de arquivos com posições de texto, códigos e estrutura compatíveis, e lista os que não pôde vincular. O vínculo não modifica o jogo nem preenche a memória.

Em **Importar → Backups RPG Maker**, escolha um backup do projeto atual e marque quais arquivos quer restaurar. Feche o jogo antes de confirmar. O app verifica a integridade do backup e cria uma cópia do estado atual antes de substituir os arquivos. Saves e memória não são revertidos. Backups antigos sem identificação não aparecem na restauração; se forem da mesma versão e anteriores à tradução, ainda podem servir como referência para a revisão.

**Memória RPG Maker:** com **Reaproveitar traduções anteriores (RPG Maker)** marcado, o app aprende com importações bem-sucedidas e envia ao TXT apenas textos ainda não reaproveitados. Se todos vierem da memória, o TXT fica vazio e pode ser importado diretamente. O fluxo automático pula o Argos nesse caso. As memórias são separadas das do Ren'Py, em `%LOCALAPPDATA%\InterfaceTradutores\translation_memory\rpgm` no Windows.

Na barra lateral, abra **Memórias** e escolha **RPG Maker** para listar, abrir, copiar ou excluir memórias sem alterar o jogo. Em **Exportar**, a preferência de reaproveitamento é salva por projeto. Quando já há memória e a opção está marcada, o app pergunta se você quer usá-la, exportar sem ler nem atualizar a memória desta vez ou cancelar. O resumo mostra quantos textos foram reaproveitados e os arquivos com mais pendências.

O RPG Maker usa o título de `System.json` e o nome-base da pasta para associar versões. Para reaproveitar entre versões, mantenha o título e nomes como `MeuJogo-v0.4` e `MeuJogo-v0.5`. O texto e os códigos devem coincidir exatamente. Se houver variantes, o app só reutiliza quando o contexto registrado (por exemplo mapa, evento e página) as distingue. Comece com os arquivos da versão no idioma original: o app não reconstrói pares de tradução só a partir de um jogo já traduzido. Exportações antigas continuam importáveis pelo fluxo anterior, mas não criam memória automaticamente.

Quando o jogo tem plugins ativos com rótulos reconhecidos, **Incluir textos de plugins compatíveis** adiciona esses campos de exibição ao TXT. A detecção usa o nome e a estrutura do plugin, não o título do jogo. **Ver cobertura dos plugins** lista os plugins incluíveis e os que serão mantidos intactos. A opção vem desmarcada no primeiro uso e lembra a escolha por projeto. O resultado da exportação confirma se os rótulos foram incluídos. A importação desse bloco sempre faz backup de `js/plugins.js`. IDs, scripts, códigos de cor e marcadores como `%year` são preservados. Nomes de estações usados pela agricultura, chaves de categoria como `Raw` e atalhos de teclado não fazem parte dessas regras. Gere uma nova exportação para incluir esses textos.

Na tela **Tradução automática** existe a opção **Exportar + traduzir + importar automaticamente**.
Ela exporta, traduz com o serviço selecionado e segue para a importação normal. O Google não oficial pede confirmação antes de enviar textos pela internet; o Ollama processa localmente. Se uma etapa falhar ou for cancelada, o TXT exportado permanece disponível para o fluxo manual.

Na tela **Tradução automática**, os serviços mudam conforme a engine. O Ren'Py oferece Ollama, Argos (local), Chrome Translator (local) e Google não oficial; o RPG Maker oferece Argos. O método do Google usa uma resposta JSON e envia as falas pela internet, sem chave de API; funcionamento, limites e privacidade não são garantidos. Antes de enviar, o aplicativo pede confirmação. O serviço pode bloquear requisições ou mudar sem aviso.

O Google experimental agrupa até oito falas por solicitação e processa até três lotes simultâneos. Falas protegidas idênticas são reutilizadas durante a mesma execução. Se os identificadores do lote estiverem intactos e na ordem correta, só as falas que não passaram na validação são reenviadas. Se não for possível associar com segurança cada resposta à fala original, o lote é refeito fala por fala. Se um código ainda for alterado na tentativa individual, o app tenta traduzir os trechos de texto separadamente; essa recuperação pode perder parte do contexto. Se ainda houver erro, a linha é informada e o progresso é mantido. Limites de acesso e erros de rede não são contornados. O resultado informa tempo, requisições, lotes refeitos total ou parcialmente, reenvios evitados e falas recuperadas por trechos.

Para projetos grandes, a opção **Ritmo econômico** usa um lote por vez e espera pelo menos um segundo entre requisições, inclusive nas tentativas individuais. Isso não garante evitar bloqueios. Ao receber HTTP 429, o app pausa novos envios, salva as falas validadas e mostra a contagem regressiva. Respeita o prazo do serviço ou, sem prazo, espera 60 segundos na primeira pausa e 120 na segunda. Faz até duas retomadas automáticas, com um lote por vez. Se a espera pedida passar de 15 minutos ou o limite persistir, encerra a execução preservando o progresso. O tempo em pausa não entra no tempo ativo.

O TXT original permanece intacto. O resultado completo fica em `all_translations.google_ptbr.txt`. O checkpoint guarda falas validadas mesmo quando terminam fora de ordem e fica vinculado ao projeto, ao TXT e aos dados da exportação. Após fechar o app, use **Abrir exportação salva** na tela **Tradução automática** para recuperar a última exportação Ren'Py com progresso. Checkpoints antigos continuam legíveis quando o TXT é o mesmo. Se o progresso não corresponder à exportação, o app oferece apagá-lo somente após confirmação. O método móvel foi removido; seus arquivos antigos não são apagados nem usados pelo Google padrão.

Para continuar manualmente, cancele a tradução se ela estiver pausada e clique em **Exportar pendências**. Use **Abrir TXT das pendências** ou **Abrir pasta das pendências** para localizar o arquivo. Traduza só esse TXT sem alterar seus cabeçalhos e placeholders. Depois clique em **Carregar pendências traduzidas**. Use a cópia mais recente: o app confere os identificadores, remonta as falas na ordem original e seleciona o TXT completo na tela **Importar**, sem alterar o jogo. O app verifica a estrutura, não a qualidade da tradução. Falas com mais de 4.000 caracteres podem ser concluídas nesse fluxo manual.

Falhas temporárias de rede ou respostas HTTP 500/502/503/504 sem prazo de espera são tentadas novamente até duas vezes, com intervalos crescentes. HTTP 429 interrompe a operação e preserva o progresso: não há troca automática de método nem tentativa de contornar o limite. Se o servidor indicar um prazo com `Retry-After`, ele é informado; respostas que indicam prazo não são repetidas antes dele.

O tempo exibido ao final é a soma do tempo ativo das tentativas, sem incluir o período parado entre elas. O tempo é salvo no checkpoint periodicamente, ao cancelar e em caso de falha; um encerramento inesperado pode perder os segundos desde o último salvamento. Checkpoints anteriores a esse recurso continuam funcionando, mas o tempo das tentativas anteriores não está disponível e será indicado como tal. A contagem de requisições e de recuperações corresponde apenas à última execução.

### Godot experimental

Selecione **Godot (experimental)** e a pasta com o `.exe` e o `.pck` de mesmo nome. O perfil de **The Collector v0.1.1 (Godot 4.7.2)** cobre 709 entradas em 24 recursos. A extração por estrutura reconhece grupos de diálogos e chamadas de exibição desse pacote, sem traduzir identificadores ou constantes compartilhadas com usos não reconhecidos. Use **Ver cobertura Godot** para conferir o que entrou no TXT e os recursos fora do extrator. A cobertura estendida exige o pacote original exato. Não há extração genérica de todo jogo Godot, OCR, nem suporte a pacotes criptografados ou embutidos neste piloto.

Exporte o TXT e traduza manualmente ou use **Exportar + traduzir + gerar cópia**. O fluxo automático usa Argos e pede confirmação para gerar a cópia; a revisão só é necessária se houver bloqueios ou se você quiser editar. A **Revisão Godot** compartilha a busca, substituição, filtros, navegação por linha e painel de avisos das outras engines, com falas vizinhas nos blocos de diálogo reconhecidos. Preserve a ordem dos marcadores. O original fica intacto, e uma referência de revisão acompanha cada cópia. Selecione **English** no jogo para testar os textos em PT-BR.

Na revisão, use **Antes de gerar a cópia** para editar e salvar o TXT, inclusive se você recusou gerar a cópia no fluxo automático. O app lembra o TXT selecionado para a exportação atual. **Última cópia jogável** abre o resultado aplicado para consulta. A cópia só é necessária para jogar com a tradução; o app não substitui o pacote original.

**Reaproveitar traduções anteriores (Godot)** salva traduções após gerar uma cópia verificada. Nas próximas exportações, o TXT inclui apenas o que está pendente; se tudo vier da memória, a cópia é gerada sem rodar o Argos. É possível corrigir textos reaproveitados na revisão e aplicar as correções ao gerar outra cópia. Se o jogo já tinha uma cópia traduzida neste app, a exportação pode iniciar a memória com ela, após verificar se corresponde ao pacote original. Use **Memórias → Godot** para abrir, salvar uma cópia ou excluir a memória. **Ver relatório da cópia Godot** mostra, por recurso, os textos aplicados, alterados e reaproveitados.

Para rodar o piloto a partir do código-fonte, use Python 3.14 ou mais recente para ler scripts compactados com Zstandard. O executável inclui esse suporte.

### Argos offline para Ren'Py, RPG Maker e Godot

Selecione **Argos (local, experimental)** para traduzir de inglês para português brasileiro. No primeiro uso, o app pede autorização para baixar cerca de 66 MB do [modelo Argos 1.9](https://github.com/argosopentech/argospm-index/blob/main/index.json). O pacote é verificado antes de instalar em `%LOCALAPPDATA%\InterfaceTradutores\models\argos` no Windows. Depois disso, a tradução roda na CPU e não envia falas pela internet. O modelo é derivado do OPUS-MT de Jörg Tiedemann e Santhosh Thottingal (EAMT 2020, CC BY 4.0).

No Ren'Py, se já houver progresso do Google para a mesma exportação, o Argos pode reaproveitá-lo sem alterar o checkpoint original. O resultado vai para `all_translations.argos_ptbr.txt` no Ren'Py ou `rpgm_translations.argos_ptbr.txt` no RPG Maker. Se algumas falas não passarem na validação, o progresso do Argos fica salvo: selecione esse motor para retomar ou use **Exportar pendências** e **Carregar pendências traduzidas**. Revise a tradução antes de importar: o validador verifica a estrutura, não o sentido.

Se você já terminou a tradução de um jogo Ren'Py e fechou o app, selecione o mesmo jogo em **Projeto** e abra o TXT traduzido em **Importar**. Com os arquivos da exportação ainda no workspace, o app recupera a exportação sem precisar gerar outro TXT ou retomar um checkpoint. O botão **Recuperar última exportação** também pode ser usado nessa tela.

Em CPUs com mais núcleos, o Argos processa lotes em paralelo sem alterar o modelo, a quantização, o tamanho de lote de 16 ou o `beam_size=4`. A saída continua na ordem da exportação. O tempo ativo também é mostrado quando sobram falas pendentes.

O Argos usa um glossário local para rótulos, preferências e mensagens de confirmação da interface Ren'Py em `screens.rpy` e `common.rpy`. A lista é revisada em PT-BR, com os [arquivos de tradução do Ren'Py](https://github.com/renpy/renpy/tree/master/launcher/game/tl/portuguese) como referência. Termos reconhecidos não precisam passar pelo modelo; a mesma palavra em uma fala continua sendo traduzida normalmente. O Argos também mantém os dias, meses e formatos de data/hora reconhecidos nesses arquivos iguais ao original. Essas regras entram em novas exportações. Para corrigir apenas alguns textos de um jogo já traduzido, use a tela **Revisão Ren'Py**.

### Chrome Translator local para Ren'Py

Selecione **Chrome Translator (local, experimental)** para traduzir de inglês para português. Requer o Google Chrome atualizado com a [Translator API](https://developer.chrome.com/docs/ai/translator-api) disponível. O app abre o navegador em segundo plano com um perfil separado em `%LOCALAPPDATA%\InterfaceTradutores\chrome-translator-profile` no Windows. O Chrome pode baixar o modelo na primeira execução, mas as falas são traduzidas no dispositivo em uma página local sem acesso à rede.

O TXT concluído fica em `all_translations.chrome_pt.txt`. Na recuperação de marcadores, o Chrome reaproveita traduções validadas de trechos idênticos durante a execução, sem alterar a validação de cada fala. O resultado separa o tempo de preparação do tempo de tradução e validação. Se faltar alguma fala, use **Exportar pendências** e depois **Carregar pendências traduzidas**, com o Chrome selecionado. No fluxo automático, o app pede confirmação antes de importar, para permitir revisão.

### Memória de tradução Ren'Py

Por padrão, a opção **Reaproveitar traduções anteriores (Ren'Py)** fica ativada na tela Exportar.

- Na primeira exportação de um jogo, todas as falas são incluídas no TXT.
- Após uma importação bem-sucedida, o app salva as traduções em `%LOCALAPPDATA%\InterfaceTradutores\translation_memory\renpy`.
- Em versões novas do mesmo jogo, falas com o texto original idêntico são reaproveitadas automaticamente; o TXT contém somente falas novas ou alteradas.
- A importação combina as traduções reaproveitadas com as novas e atualiza a memória ao finalizar.
- Se não houver fala nova, o fluxo automático pula a tradução e importa diretamente a partir da memória.
- O arquivo interno `renpy_export_plan.json`, no workspace Ren'Py, mantém a sequência completa necessária para a importação. Não edite ou remova esse arquivo entre exportar e importar.
- Na tela **Memórias**, escolha **Ren'Py** para listar as memórias salvas com quantidade de falas, datas e tamanho. Ela permite abrir o JSON, abrir a pasta, salvar uma cópia ou excluir uma memória específica. A exclusão não altera os arquivos do jogo.

O reaproveitamento usa correspondência exata do texto original protegido. Uma fala que o desenvolvedor alterou é tratada como nova, mesmo que a alteração seja pequena.

Após exportar, o resumo mostra o total, as falas reaproveitadas, as novas ou alteradas e os arquivos com mais falas pendentes. Não é possível distinguir com segurança falas novas de alteradas, por isso elas aparecem juntas. No fluxo automático é possível interromper antes da tradução ou importação.

Na tela Exportar, **Escolher pastas Ren'Py a ignorar** permite marcar pastas dentro de `game/tl/<idioma>`. As subpastas também são ignoradas, sem excluir arquivos, e a escolha é lembrada pelo nome normalizado do jogo para uso em novas versões. Jogos diferentes com o mesmo nome normalizado podem compartilhar essa preferência, então confira a lista antes de exportar. O filtro reduz o texto a traduzir, mas não garante acelerar o carregamento do jogo.

Na importação Ren'Py, o backup é ativado por padrão e sua escolha fica salva. O app prepara arquivos temporários e confere o plano, as falas e os placeholders antes de substituir os arquivos; se o projeto mudou após a exportação, exporte novamente. O resumo por arquivo fica em `renpy_import_report.json` no workspace, junto ao log detalhado `renpy_import_log.txt`. A validação não substitui a compilação do Ren'Py. As substituições são individuais: uma falha durante essa etapa pode deixar alterações parciais, e a mensagem informa os arquivos já substituídos e o caminho do backup, quando ativado.

As falas geradas também são verificadas quanto a aspas, quebras de linha e caracteres de controle inválidos. Aspas internas corrigidas automaticamente são registradas como aviso para revisão; a validação não consegue garantir que a tradução preserve o sentido ou que todo código do jogo compile.

Antes de importar, a revisão apresenta avisos sobre aspas, possíveis repetições do original, falas aparentemente vazias ou desproporcionais e texto igual ao original. São indícios sujeitos a falsos positivos; a revisão não altera o TXT. A tabela mostra até 500 ocorrências, com o total indicado.

Na tela Importar, **Backups Ren'Py** lista os backups identificados para o caminho do projeto, mostra os arquivos e cria uma nova cópia antes de restaurar. Por segurança, backups anteriores a esta funcionalidade, sem identificação do projeto, não são restaurados automaticamente. A restauração não reverte a memória de tradução. **Histórico Ren'Py** registra as operações posteriores à atualização; dê dois cliques em uma linha para ver os detalhes. O histórico usa o nome normalizado do jogo, portanto confira o caminho para distinguir jogos com nomes semelhantes.

O botão opcional **Verificar projeto com SDK** executa o Lint do Ren'Py compatível sobre o projeto atual, após confirmação, e salva um relatório no workspace. O SDK pode executar código do jogo e modificar arquivos; use apenas com jogos confiáveis. Essa verificação não testa uma cópia antes da substituição, não substitui o teste do jogo e pode ser cancelada.

A memória também registra o caminho do projeto e os nomes normalizados dos executáveis encontrados. Se outro projeto gerar a mesma chave de memória, mas tiver executáveis diferentes, o aplicativo pede confirmação antes de reutilizá-la. Memórias antigas continuam funcionando e recebem essas informações após uma importação. A verificação é um alerta: nomes de executáveis podem mudar entre versões ou ser compartilhados por jogos diferentes.

Correções salvas pela tela **Revisão Ren'Py** com **Atualizar memória** podem ser reaproveitadas pelo mesmo personagem em versões futuras do jogo. A associação usa o identificador da fala no script (por exemplo, `ana` ou `mc`), não o nome exibido no jogo. Quando existe uma correção por personagem, a tradução genérica dessa frase não é mais usada para outros personagens. Falas sem personagem identificado são corrigidas somente no jogo; menus e textos de interface continuam usando a memória genérica. Se a frase depender da pessoa com quem o personagem fala ou da cena, salve sem atualizar a memória.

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

## Suporte Unity (Experimental)

No Unity, o app trabalha em modo offline (sem API/runtime):

- A entrada esperada é a raiz do jogo.
- O app resolve automaticamente a pasta `*_Data`.
- Exporta/importa apenas arquivos textuais suportados: `.json`, `.csv`, `.tsv`, `.txt`, `.xml`, `.yml`, `.yaml`.
- No modo textual, ignora arquivos binários e técnicos (ex.: `.assets`, `.bundle`, `.dll`, `.exe`, `.meta`, `.manifest`).

Artefatos no workspace da engine Unity:

- `unity_translations.txt`
- `unity_placeholders.txt`
- `unity_mapa_arquivos.json`
- `unity_import_log.txt`

Limitações desta fase:

- O modo textual não altera arquivos binários Unity. A opção experimental de tabela de idioma descrita abaixo pode modificar um bundle selecionado.
- Overlay Unity ficou fora do escopo neste V1.

## Unity V1.1 (tables de idioma)

No Unity com Addressables (`StreamingAssets/aa`), o app pode detectar bundles de table de idioma.

- Na tela **Projeto**, selecione Unity e use **Detectar tabelas de idioma Unity**.
- Se houver múltiplas tabelas, selecione a desejada na lista antes de exportar.
- A seleção vale para o projeto atual durante a sessão.
- Se nenhuma table for selecionada, o export/import Unity usa apenas arquivos textuais comuns.
- A leitura e a gravação dos bundles dependem de UnityPy. Faça backup e teste em uma cópia do jogo: esse fluxo ainda precisa de validação com jogos reais.

## Preparação Ren'Py

Na tela **Projeto**, com Ren'Py selecionado, estão disponíveis as ferramentas de preparação:

- `Detectar versão`: tenta encontrar a versão lendo `renpy/version.py`, `renpy/__init__.py` e `log.txt`.
- `Abrir jogo para preparação`: inicia o jogo para tentar detectar a versão do Ren'Py e solicita o encerramento após a detecção. Se a versão não for detectada em 60 segundos, o jogo continua aberto e deve ser fechado manualmente.
- `Executar UnRen`: usa a pasta configurada do UnRen, executando o script a partir da própria pasta e passando o projeto como único argumento. No Windows, abre um console separado e mantém a mensagem visível se o script retornar um erro.
- **Ferramentas Ren'Py**: em **Projeto**, abre os controles do URM, Galeria Soft e Galeria Hard. Feche o jogo antes de alterná-los. O URM instala `game/0x52_URM.rpa`; os modos de galeria instalam apenas a respectiva subpasta em `game/_mods`. Soft e Hard não podem ficar ligados juntos. Comece pelo Soft: o Hard pode ser incompatível com o jogo.
- Os mods são opcionais e não vêm no executável nem neste repositório. Aponte o painel para a pasta local `Ferramentas` se ela não for detectada. Ela deve conter `Mod Universal tipo save editor/0x52_URM.rpa`, `soft/game/_mods/ZLZK_UGU_soft` e/ou `hard/game/_mods/ZLZK_UGU_hard`. O painel não sobrescreve instalações manuais nem remove arquivos alterados. Desativar um mod retira seus arquivos, mas não desfaz alterações já gravadas nos saves.

### Revisão Ren'Py

A página **Revisão Ren'Py** abre os `.rpy` do jogo selecionado, mesmo se ele foi traduzido fora do app. Mostra arquivo, linha, texto original, tradução e o identificador do personagem quando disponível. Abaixo do editor, a fala anterior e a próxima do mesmo arquivo ajudam a conferir o contexto, mesmo quando a busca esconde essas linhas. O modo **Antes de importar** permite revisar o TXT da exportação atual sem alterar o jogo. As falas recuperadas da memória são somente leitura nesse modo.

Use `Ctrl+F` para buscar, `Ctrl+H` para substituir na tradução ou `Ctrl+G` para ir a uma linha. A busca oferece regex, diferenciação de maiúsculas, palavra inteira e filtros por arquivo ou aviso. Substituir em lote mostra uma prévia e não grava nada até **Salvar**.

A importação sem avisos não abre a revisão. Quando houver alertas, o painel permite ir até a fala e marcar falsos positivos como vistos. Erros estruturais não podem ser dispensados. Salvar no jogo cria um backup e pode atualizar a memória se você marcar essa opção. O modo de revisão é opcional: ative-o com o jogo fechado, reabra e use `Shift+R` uma vez para iniciar a recarga nativa. Se não recarregar, repita o atalho ou reabra o jogo.

### Diagnóstico Ren'Py

Em **Projeto → Diagnóstico Ren'Py**, use **Executar Lint** para verificar os scripts já instalados com um SDK compatível. Se o jogo não abrir, confira **Erros de script**, **Traceback do jogo** e **Log do jogo**, quando existirem. O Lint não corrige os scripts, não avalia a qualidade da tradução e executa o código de inicialização; use somente em projetos confiáveis, com o jogo fechado. O relatório pode ser lido, copiado ou aberto no editor pelo painel. O atalho para o Lint também permanece na tela **Importar**.

**Ativar console (Shift+O)** instala um auxiliar removível que libera apenas o console, sem habilitar o modo desenvolvedor. Feche e reabra o jogo após ativar ou desativar. Se o modo de revisão já estiver ativo, o Ren'Py já permite o atalho. No jogo, `Shift+O` (letra O) abre o console e `Esc` fecha. Para começar sem alterar o jogo, use `help` ou consulte o idioma atual com `_preferences.language`. O console pode executar código e alterar o estado do jogo; não cole comandos de origem desconhecida. [Ferramentas de diagnóstico do Ren'Py](https://www.renpy.org/doc/html/developer_tools.html)
- Os SDKs são procurados na pasta configurada, no padrão `renpy-<versão>-sdk`, com `renpy.exe` (Windows) ou `renpy.sh` (Linux) na raiz.
- `Abrir launcher`: abre o launcher compatível com a versão detectada (mesmo `major.minor`, patch mais próximo).
- `Launcher manual`: permite escolher um launcher quando não há compatível automático.

Na tela Importar, a opção **Aplicar force_language.rpy após importar** é opcional e desativada por padrão. Quando marcada, o app usa o arquivo configurado e pede confirmação antes de substituir um arquivo existente.

Se o jogo troca de idioma ao clicar num seletor próprio, `force_language.rpy` não impede essa troca. Com a tradução já aplicada e o jogo fechado, use **Importar → Adicionar idioma aos menus do jogo**. O app mostra os seletores compatíveis antes de gravar, preserva as opções existentes e cria um backup restaurável em **Backups Ren'Py**. Só são alterados menus simples com botões `Language(...)` em arquivos `.rpy` acessíveis. Seletores dinâmicos, ações personalizadas e jogos que só têm `.rpyc` não recebem alterações automáticas.

Na exportação Ren'Py, arquivos de tradução como `common.rpy`, `options.rpy` e `screens.rpy` também são processados. Tags e placeholders técnicos, por exemplo `{#weekday}`, são protegidos e restaurados na importação para preservar o funcionamento do jogo.

Observação de segurança:

- Se você selecionar a raiz do jogo (com `game/` e `renpy/`), o export/import processa apenas `game/tl/<idioma>` e não altera `game/*.rpy` nem `renpy/common`. O nome do idioma é configurável; `portuguese` é o padrão.

Na interface Tkinter antiga, as configurações persistentes ficam em:

- `%LOCALAPPDATA%\InterfaceTradutores\settings.json`
- Linux: `${XDG_DATA_HOME:-~/.local/share}/InterfaceTradutores/settings.json`

## Scripts legados (compatibilidade)

Os scripts continuam executáveis diretamente, agora usando o núcleo novo:

- `exportador_unificado.py` (Ren'Py export)
- `importador_unificado.py` (Ren'Py import)
- `extrator_rpgm.py` (RPGM export)
- `importador_rpgm.py` (RPGM import)

Esses scripts mantêm o comportamento de abrir diálogo de pasta e usar a pasta atual como workspace.
