# UI.01 — fundação visual (em revisão)

## Extensão 09.3 — clipes automáticos

O painel acrescenta o destino **Clipes automáticos**, com os mesmos tokens locais,
cartões e controles existentes. Há início/fim manual de partida, preferências numéricas,
opt-in experimental explícito, estado consultado a cada 2 s, cotas e contadores reais.
Biblioteca recebe filtro de partida, pontuação e navegação direta aos MP4s.

Validação visual desktop: Edge headless em 1366 × 1100 contra instância isolada na
porta 8093, desconectada, sem mídia real. Captura local em
`.tmp/mission-09.3/automation-desktop.png`. Testes DOM em Node verificam ações,
estado desconectado, preservação de edições e ausência de ativação no carregamento.
A adaptação para telas menores está em CSS; não foi homologada em dispositivo móvel.

A interface mantém os fragmentos de controles existentes e os organiza em uma estrutura compartilhada em `src/volleycuts/web/layout.py`. A navegação por fragmentos é feita por `static/ui.js`; estilos e ícone são locais. O cabeçalho consulta as APIs existentes e informa falhas de consulta. Fotos de perfil remotas não são carregadas automaticamente. Nenhum contrato ou fluxo de autenticação foi alterado.

Os cinco arquivos originais de Desing/ permanecem preservados. Na revisão UI.01, não foi possível abrir o aplicativo Pencil. Na UI.02, Desing/VolleyCuts.pen foi interpretado localmente como JSON (SHA-256 85EDE001F7E39DFD781D5F22BD8B40816C1B960FE1163E10E7C6C4A1261D1D0C); isso permite comparar a estrutura e as propriedades, mas não substitui uma renderização homologada no Pencil. O ícone usado pela interface é uma cópia local; a navegação usa SVGs locais, sem CDN.

Para a regressão completa no Windows, defina `VOLLEYCUTS_TEST_FFMPEG_DIR` para a pasta com `ffmpeg.exe` e `ffprobe.exe`, e `VOLLEYCUTS_TESSDATA_DIR` para a pasta do modelo OCR, antes de rodar `python -m pytest`. A validação deve usar dados vazios ou sintéticos, sem conta Twitch.

## UI.02 — Dashboard e monitoramento (em revisão)

A UI.02 reutiliza os controles e APIs existentes, sem mudança de contrato, banco, OAuth ou motor. Os dados são locais: biblioteca com limite de 200 itens recentes; visão com limite de 100 eventos recentes; somente SCORE_CHANGED e VISUAL_MARKER são exibidos. Os contadores deixam explícito que não representam totais históricos nem totais completos da sessão. A prévia é um frame estático solicitado manualmente e compartilha frame/token com a calibração existente. O corte local usa os últimos 30 segundos somente quando há 30 segundos contínuos no buffer. Nenhuma conexão extra de vídeo ou decodificação contínua foi adicionada.

### Comparação com Desing/VolleyCuts.pen

O arquivo contém as páginas 01, 02, 08 e 09 solicitadas. A comparação abaixo é estrutural e baseada nos nós, coordenadas, dimensões, textos e variáveis do JSON; não afirma equivalência integral de pixels.

| Página | Correspondências implementadas | Diferenças observadas |
| --- | --- | --- |
| **01 · Dashboard** | Quadro de referência 1366 × 768; menu lateral de 188 px; cabeçalho de 56 px; título, descrição e ações; quatro indicadores; grade de prévia/eventos e área inferior; cartões com raio 8 px e comandos com raio 5 px. A grade de prévia usa proporção 1,57:1 (cerca de 686 × 437 px na largura útil de 1134 px), próxima dos 684 × 436 px do PEN. | A UI inclui uma faixa extra com canal, categoria, estado, espectadores e início, antes dos indicadores. Os indicadores usam cortes disponíveis, revisão pendente, eventos visuais e tempo de transmissão; substituem amostras fictícias de relevância. A prévia não tem controles de player, selo de live ou resolução/FPS. A fila mostra trabalhos reais sem percentuais inventados; recursos mostram buffer/OCR em vez de CPU/RAM. |
| **02 · Monitoramento** | Cabeçalho de seção a 1366 × 768; cartões para transmissão, conectividade, captura e inteligência visual; controles de captura existentes continuam abaixo da visão geral; cartões usam os tokens locais e raio 8 px. | O PEN desenha prévia 760 × 316 px, quatro eventos ilustrativos, linha do tempo 1134 × 102 px e diagnóstico 1134 × 104 px. A UI usa quatro cartões de estado/diagnóstico em duas colunas e lista somente eventos reais suportados. Não há uma linha do tempo comum confiável nem medições de FPS/atraso/módulos para preencher os desenhos sem inventar dados. PTS é apresentado em segundos da linha de mídia e nunca convertido em horário real da transmissão. |
| **08 · Estados da sessão** | O JSON contém os quadros “Canal offline” e “Falha de conexão”. A UI distingue Twitch desconectada, canal offline, transmissão ativa, monitoramento/captura desativados, reconexão, erro de comunicação, buffer abaixo de 30 s e OCR não calibrado. Offline é estado de espera, não erro. | Os quadros do PEN usam métricas de hardware e trabalhos de demonstração; a implementação mostra ausência/indisponibilidade dos campos reais e preserva os controles condicionais. O início automático só é indicado quando a preferência correspondente está habilitada. |
| **09 · Design system** | Os 12 tokens principais coincidem: #0D0F14, #151821, #1C202B, #262B36, #8B5CF6, #A78BFA, #22C55E, #F59E0B, #EF4444, #38BDF8, #F1F5F9 e #94A3B8. Títulos do Dashboard/Monitoramento usam 28 px; cartões 8 px e botões/campos 5 px. | Inter não é distribuída; a pilha usa Inter quando instalada e cai para Segoe UI/Arial. A implementação usa uma escala próxima, mas há medidas pontuais (margens 20/22/25 px e alguns espaçamentos legados) fora da lista 4/8/12/16/24/32 px. O protótipo tem ícones Lucide e amostras de diálogos, skeletons e estados de biblioteca; a UI usa SVGs locais próprios e não reproduz integralmente essas amostras. |

A barra lateral e o cabeçalho seguem as dimensões do protótipo. No Dashboard, as quatro colunas de indicadores têm aproximadamente 274,5 px com intervalos de 12 px, contra 273 px e intervalos de 14 px no desenho. O menu mantém os seis destinos funcionais do produto; os rótulos não são idênticos ao protótipo (“Biblioteca”/“Reconhecimento visual” no lugar de “Cortes”/“Editor”). Sombras, pesos de fonte, ícones, conteúdo e estados vazios não foram comparados por imagem renderizada do Pencil. Portanto, a correspondência visual é parcial e requer revisão humana.

O estado de reconexão é separado de offline; a falta de buffer habilita/desabilita explicitamente a ação local. EventSub, Helix, supervisor, reconexões, qualidade, retenção, lacunas e estados da fila são apresentados somente quando expostos pelas APIs. Helix não fornece um estado independente. Não foram simulados gráficos, pontuações, ataques, bloqueios, áudio, chat, uso de recursos do computador ou progresso percentual.

As consultas comuns do cabeçalho e das páginas compartilham cache de um segundo; GETs simultâneos são deduplicados, mutações invalidam o cache e a prévia fica fora do cache. Os ciclos de atualização são sequenciais e pausam em abas ocultas. O formulário de monitoramento carrega a configuração uma vez, sem sobrepor edições em andamento. Scripts, folhas e ícones são servidos localmente sob a CSP existente. A tela foi conferida em 1366 × 768 e 1920 × 1080 com estado local desconectado. As imagens foram geradas pelo Edge headless contra o servidor loopback, com perfil isolado, banco temporário vazio e sem acesso a serviços externos:

- [Dashboard — 1366 × 768](ui-screenshots/dashboard-1366x768.png)
- [Monitoramento — 1366 × 768](ui-screenshots/monitor-1366x768.png)
- [Dashboard — 1920 × 1080](ui-screenshots/dashboard-1920x1080.png)
- [Monitoramento — 1920 × 1080](ui-screenshots/monitor-1920x1080.png)

No Dashboard a 1366 × 768, a fila e os dados de buffer começam abaixo da dobra; a imagem dessa resolução não mostra a página inteira. Em 1920 × 1080 toda a grade do Dashboard aparece. As capturas demonstram somente a apresentação do estado desconectado/offline sem dados reais; não são evidência de sessão ativa.

### Investigação do teste intermitente de visão

O teste registra a chave no início de `SlowProcessor.analyze`, antes de concluir seu `await` e antes de `record_frame`. A parada cancela a tarefa `_analyze`; a retomada consulta o watermark e revisita frames não confirmados. Assim, a mesma chave pode aparecer duas vezes na lista de chamadas mesmo quando a primeira tentativa foi cancelada antes do checkpoint; isso é processamento iniciado novamente, não prova de duas análises concluídas. `record_frame` verifica o watermark e grava eventos e progresso na mesma transação, usando IDs de evento com `INSERT OR IGNORE`; a duplicação de chamadas observada no CI não demonstra duplicação persistida. Há ainda janela em que `asyncio.to_thread` continua uma gravação após cancelamento, que merece investigação isolada com sincronização determinística. O teste usa esperas fixas e pode parar em qualquer ponto; os resultados observados não demonstram que o motor esteja correto em todas as corridas. Nenhum timeout ou asserção foi enfraquecido; recomendação: teste separado com barreiras nos limites de análise e commit e, se necessário, correção dedicada.



## UI.03 — Biblioteca de cortes (em revisão)

A biblioteca reúne os registros retornados por GET /api/v1/clips (até 200 recentes) e mantém distintos os estados de LOCAL_CAPTURE e TWITCH_OFFICIAL. Busca, origem, processamento, revisão, duração, datas e sessão identificável são filtros locais; ordenação usa data ou duração. O cabeçalho informa o número exibido e as contagens de revisão dentro dessa amostra recente, sem apresentá-las como totais históricos. Alternar grade/lista conserva os filtros e a seleção. Miniaturas não são fabricadas: enquanto não houver poster real, a grade apresenta um espaço reservado neutro.

A reprodução usa um único elemento de vídeo na área de detalhes, com preload="none". O endereço GET /api/v1/clips/{clip_id}/media só é atribuído após ação explícita; fechar detalhes pausa, remove a fonte e chama load() para liberar a mídia. Atualizações preservam o elemento e a posição da reprodução quando o mesmo item continua pronto. Aprovação, rejeição e download usam os endpoints locais existentes; download oficial manual continua disponível somente nos estados permitidos pelo serviço. Edição, exclusão e ações em lote não são expostas porque não fazem parte dos contratos desta missão.

Os controles oficiais ficam recolhidos por padrão. A ação de criação continua desativada até o estado local confirmar configuração e consentimento, canal ao vivo e os dois escopos necessários. Nenhuma conta, credencial, transmissão ou mídia real foi usada na validação.

### Comparação estrutural com Desing/VolleyCuts.pen

A página 03 · Cortes contém quadros de grade e lista a 1366 × 768. No quadro de grade, os filtros começam em y=177 e têm 34 px de altura; os cartões começam em y=231 nas coordenadas x=210, 593 e 976, medem 368 × 231 px, têm intervalos de 15 px e área de prévia 366 × 120 px. Painéis usam raio 8 px e controles raio 5 px. No navegador a 1366 × 768, a UI mantém o menu de 188 px e cabeçalho de 56 px do shell, posiciona os filtros em y=176,97 e a grade em y=231,56, com cartões de 367 × 231 px e prévias de 365 × 120 px; o intervalo horizontal de 15 px e os raios coincidem. A área de conteúdo começa em x=204, seis pixels antes da referência x=210. A grade tem três colunas; a 1920 × 1080, cada cartão cresce para cerca de 557 × 231 px. Títulos dos cards usam 15 px contra 16 px do PEN; metadados usam 11 px contra 12 px. Os doze tokens principais de 09 · Design system coincidem com o tema local.

Diferenças observadas: o quadro de lista do PEN posiciona uma tabela de 1134 × 381 px em y=182, com seis linhas ilustrativas e colunas para título, duração, data, relevância, processamento e revisão; os comandos do corte selecionado ficam separados abaixo da tabela. Na UI a 1366 × 768, filtros e resumo permanecem visíveis e deslocam a tabela para y=231,56; o quadro real medido é 1146 × 206 px com quatro registros sintéticos e sete colunas (título, origem, processamento, revisão, duração, data e ações). Relevância foi omitida porque a API não expõe essa medida; origem e abertura de detalhes foram acrescentadas. A seleção exibe detalhes e ações abaixo da tabela, sem painel lateral. O PEN usa exemplos de partidas, datas, pontuações e imagens generated*.png; a UI não apresenta esses dados nem finge que o placeholder é miniatura. Não há filtro de relevância. Editar e Excluir foram omitidos porque a API não oferece esses contratos. A criação oficial fica em uma seção recolhida para explicitar que pode publicar no canal e permanece desligada por padrão. Em resoluções estreitas, a grade cai para duas colunas e depois uma.

A análise da página 09 confirmou os valores dos tokens estruturais (#0D0F14, #151821, #1C202B, #262B36, #8B5CF6, #A78BFA, #22C55E, #F59E0B, #EF4444, #38BDF8, #F1F5F9 e #94A3B8). A comparação é baseada no JSON (nós, dimensões, coordenadas, textos e tokens), não em renderização do Pencil. As capturas do navegador registram a implementação executada com registros sintéticos; elas são evidência da aplicação, não comprovam equivalência integral de pixels com o PEN. A revisão final de equivalência visual permanece humana.

O relatório de investigação de tentativas repetidas de análise em docs/UI.md (seção “Investigação do teste intermitente de visão”, iniciada na UI.02) permanece válido: tentativas reprocessadas após retomada não demonstram, por si só, dois eventos persistidos. A UI.03 não altera nem corrige o motor visual.

### Capturas e validação local UI.03

As capturas foram produzidas pelo Edge headless nas dimensões indicadas, com um banco temporário de registros sintéticos e um segundo banco vazio. A captura do player mostra um MP4 de 3 segundos com áudio gerado pelo FFmpeg local; os endpoints de reprodução e download responderam HTTP 200 (6.267 bytes), e o navegador decodificou o vídeo. Nenhuma transmissão, credencial ou endpoint externo foi acessado. A regressão completa local (`python -m pytest -q`, com `VOLLEYCUTS_TEST_FFMPEG_DIR` e `VOLLEYCUTS_TESSDATA_DIR` apontando para o ambiente virtual existente) terminou com 318 testes aprovados em 758,06 s e um aviso de depreciação do Starlette/AnyIO. `ruff format --check .`, `ruff check .`, `pip check`, `node --check src/volleycuts/web/static/clips.js` e `scripts/check_javascript.py` também passaram. Nenhuma dependência foi instalada.

- [Grade — 1366 × 768](ui-screenshots/clips-grid-1366x768.png)
- [Grade — 1920 × 1080](ui-screenshots/clips-grid-1920x1080.png)
- [Lista — 1366 × 768](ui-screenshots/clips-list-1366x768.png)
- [Lista — 1920 × 1080](ui-screenshots/clips-list-1920x1080.png)
- [Player aberto — 1366 × 768](ui-screenshots/clips-player-1366x768.png)
- [Biblioteca vazia — 1366 × 768](ui-screenshots/clips-empty-1366x768.png)
