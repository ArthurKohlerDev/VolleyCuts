# Registro de decisões

## D29 — 09.7.1: origem pública, manifesto e PTS verificáveis (2026-12-04)

O operador autorizou uma VOD pública específica para a prova. A versão Streamlink
fixada possui caminho de VOD independente do client-integrity de LIVE. A prova confirmou
acesso e recuperação dos mesmos segmentos no início/meio/fim, com origem PTS constante.
Seek direto em TS falhou; normalizar somente a janela para MP4 com stream copy resolveu
o recorte e preservou A/V. Isso substitui o bloqueio de acesso da D28 para o formato
público TS/H.264/AAC comprovado, sem usar cookies, credenciais ou mídia restrita.

Decisão: manter acesso de rede em worker supervisionado, destinos registrados a partir
do manifesto, DNS público/IP fixado com certificado original, sem redirecionamentos.
Analisar segmentos sequencialmente, descartar temporários e guardar apenas hash/tempos;
recuperar janelas depois do ranking global e conferir o mesmo conteúdo antes do renderer.
Migração aditiva 15, cache de OCR somente para pixels idênticos e um próximo segmento
limitado em espera. Nenhuma dependência nova; Requests/urllib3 já estão no lock do
Streamlink. Produção verifica proprietário via Helix; prova técnica real usa autorização
explícita do operador e acesso público, sem alegar validação OAuth real. Evidências e
estado da análise integral em MISSION_09_7_1.md. PR permanece em rascunho.

O scan real encontrou mudança de resolução dentro de um TS. Manter o estado dos filtros
de amostragem evita reiniciar STARTPTS/fps; escala fixa e limite de pixels permanecem.
O comportamento passou em prova real e fixture com mudanças de resolução/cores. O ensaio
integral posterior analisou os 2.130 segmentos, classificou 526 candidatos e publicou dez
MP4s validados, sem arquivo integral da transmissão. CI do código aprovada; homologação
de conta real e qualidade esportiva continuam separadas do aceite técnico da mídia.

## D28 — 09.7: ranking global local e acesso Twitch explícito (2026-12-04)

A missão autoriza importação local quando o acesso direto não puder ser oferecido com
confiabilidade. O protótipo scoring.offline exige CSV histórico; clips.vod já oferece
renderer validado. Decisão: reutilizar o renderer e o motor visual/highlights-1, com
coordenador offline e persistência próprios, sem adaptar gravação ao buffer LIVE.
Ler toda a mídia antes do ranking e manter sua identidade aberta garante disponibilidade
local das janelas escolhidas sem copiar a gravação. Uma tarefa, memória/temporário
limitados e mutex HTTP protegem recursos. Migração aditiva 14 e origem VOD_LOCAL
conservam Biblioteca/armazenamento/revisão. Sem dependências novas ou alteração do fluxo
LIVE fora da exclusão mútua solicitada.

Get Videos verifica metadados e proprietário, mas não comprova acesso à mídia. O Streamlink
fixado foi investigado; acesso restrito, descontinuidades e alinhamento de offsets entre
duas fases ainda precisam de adaptador validado. Não foi feita integração Twitch real.
Decisão: direct_access=false e alternativa local explícita; não usar URLs assinadas,
tokens de navegador, conteúdo protegido ou download integral como atalho. O critério
principal de colar link permanece pendente, documentado na interface e no relatório.

## D27 — 09.6: destino independente e snapshots imutáveis (2026-12-03)

Autorizada escolha de pasta de clipes pelo painel, sem migrar arquivos ou instalação ativa.
Decisão: preservar os caminhos já presentes em clips, fazê-los governar render/recuperação
e separar o orçamento local da configuração Twitch. Migração 13 persiste preferência,
identificação de volume e reserva livre. Bloquear mudanças com jobs ativos e conferir
preferência na transação do enqueue evita redirecionamento por corrida. Buffer separado,
sondas exclusivas e limites protegem captura; HD ausente/trocado é erro, sem fallback.
VALIDATING publicado pode esperar retorno do HD e ser adotado sem replay/apagar MP4.
Um helper com diálogo Win32 clássico substitui Tk não utilizável nesta sessão, sem pacote
novo, com prazo e cancelamento. Campo de caminho é alternativa no painel. Validação em
outra letra usa mapeamento temporário; HD físico separado continua pendente.


## D26 — 09.5: atividade observada e destaque explicável (2026-12-03)

Autorizado um classificador experimental ao vivo, sem modelos esportivos inventados.
Decisão: confiança OCR é filtro, atividade visual normalizada é evidência de interesse,
áudio é opcional/desativado por padrão e contexto é limitado. Nenhum dado ausente recebe
bônus. Incrementos unitários confiáveis alimentam o bot; resets não contaminam grupos
nem delimitam partidas. Novos intervalos usam highlights-1; o modelo manual/legado é
preservado e identificado. PCM limitado reutiliza o lease, sem outra captura. Circuit
breakers mantêm captura independente. Revisões guardam evidência, sem treinar/pontuar
novamente. Avaliação real anotada segue pendente; não há dependência nova ou merge.


## D25 — 09.4: bot, intervalos provisórios e recuperação limitada (2026-12-03)

O mantenedor autorizou um único controle para toda a live, sem partidas manuais no fluxo
normal. Não há sinal homologado de início/fim de partida; um reset OCR não basta. A decisão
provisória é controlar volume por intervalos configuráveis (10 envios/30 min por padrão),
identificados assim no painel, preservando a preferência manual da 09.3 na área avançada.
Intervalos e identidade Twitch persistem; reconexão/restart não renovam uma cota antiga.

O coordenador reutiliza todos os workers existentes, respeita consentimento/perfil salvo e
aguarda buffer suficiente. Falhas transitórias são diferenciadas; OCR tem recuperação
supervisionada e limitada, sem parar a captura. A reserva visual passa de intervalo para ID
atômico, corrigindo ambiguidade com PTS sobrepostos e a corrida de expiração com retenção.
Não se declara a causa exata da live histórica sem evidência real. Não há gravação integral,
detector esportivo novo, dependência nova nem publicação automática.

## D24 — 09.3: partidas manuais e cota persistente (2026-12-03)

O mantenedor autorizou controles pelo painel e até dez clipes por partida. Como não
existe detecção homologada de início/fim, o operador inicia e encerra partidas; resets
de OCR não redefinem a cota. Candidatos prontos são ordenados por score antes de reservar
vagas transacionalmente e chamar o renderer existente. Envios incertos/falhos consomem
a vaga conservadoramente; `queue_full` comprovado permite liberação e backoff.

A alternativa de substituir clipes já gerados por notas futuras foi rejeitada: exigiria
apagar resultados e conhecer mídia/eventos ainda indisponíveis. Ranking persistente e
política por partida preparam seleção futura ao encerrar, condicionada à retenção/VOD
autorizada da partida inteira. Nesta etapa, a seleção é antecipada e não garante os dez
melhores momentos globais. Uma migração aditiva preserva dados legados; o reinício pausa
somente o opt-in e recupera jobs sem duplicar MP4s. Não há dependências novas.

Baseline de planejamento, 2026-12-01. Confirmado significa acordado no planejamento; proposta significa sujeita a aprovação ou validação técnica.

| ID | Status | Decisão |
|---|---|---|
| D01 | Confirmado | VolleyCuts open source, repositório público, desenvolvimento por missões com Codex. |
| D02 | Confirmado | Acompanhar a transmissão ao vivo, não depender de baixar VOD completo. |
| D03 | Confirmado | API oficial Twitch como base da integração; captura independente para análise e contingência. |
| D04 | Confirmado | Canal configurável por login/URL; modo automático do início ao fim e modo manual; inicialmente uma live simultânea. |
| D05 | Confirmado | Primeiro jogo Just Volleyball, extensível a outros; processamento local em notebook separado; publicação externa manual. |
| D06 | Proposta | Python/FastAPI/SQLite, painel web loopback, Streamlink/FFmpeg, OpenCV/OCR e transcrição local. |
| D07 | Proposta | Buffer 180 s, alvo 30 s, score 60, cooldown 15 s, parâmetros ajustáveis. |
| D08 | Proposta | OAuth público Device Code ou PKCE, armazenamento seguro no Windows. |
| D09 | Proposta | Início com Windows opcional; publicação de clipes Twitch desativada por padrão e sujeita a opt-in. |
| D10 | Proposta | Seis telas e exportação vertical/horizontal, branding personalizável, MIT para código. |
| D11 | Proposta | Metas quantitativas e roadmap de 16 missões. |

## Pontos pendentes
- Obter gravações autorizadas para reconhecer HUD e eventos; decidir quais exigem modelo.
- Aprovar visual do painel e presets verticais, retenção e orçamento de disco.
- Homologar OAuth, comportamento de publicação Twitch, sincronização VOD e recepção de stream.
- Medir desempenho no hardware alvo; decidir versões, dependências e estratégia de instalador.
- Não confundir arquitetura proposta com funcionalidades implementadas.

Novas decisões devem incluir contexto, alternativas, decisão, consequências e data. Mudança material exige aprovação do mantenedor.

## D12 — Fundação da Missão 01 (2026-12-01)

Contexto: executar API e testes localmente no Windows sem antecipar o pipeline de mídia. Alternativas: Python mais recente ou versões antigas. Decisão: Python 3.12, FastAPI 0.115.12, Uvicorn 0.34.2, SQLite da biblioteca padrão, Pytest 8.3.5 e Ruff 0.11.10, com transitivas fixadas em requirements-lock.txt. Python 3.12 é estável e dispõe de distribuição Windows e amplo suporte das bibliotecas escolhidas. Compatibilidade das dependências futuras precisa ser confirmada quando selecionadas; elas não foram instaladas nesta missão. O custo do lock é revisar e atualizar versões e licenças deliberadamente. Configuração vem de variáveis de ambiente; servidor limitado a 127.0.0.1. Logs de aplicação são JSON rotativos e mensagens de erro são genéricas para evitar vazamentos.

## D13 — Autenticação Twitch da Missão 02 (2026-12-01)

Contexto: cliente Windows público sem segredo distribuído. Alternativas: Device Code ou backend confidencial. Decisão: Authorization Code com PKCE S256, sem client secret; Client ID informado localmente, usuário autenticado independente do canal. Solicita escopo vazio, pois Get Users não exige escopos para os dados básicos; a aceitação do parâmetro vazio ainda requer homologação real. O endpoint de callback usa a mesma porta da API.

Tokens e estado necessário à sessão são criptografados pelo DPAPI do usuário Windows; o arquivo recebe somente ciphertext. O diretório admite uma instância autenticadora por vez, evitando refresh simultâneo entre processos. Validação no início e a cada 55 minutos; refresh somente após invalidação de token vencido. Uma renovação de resultado incerto requer nova autorização, evitando reuso cego. httpx, antes apenas de testes, passa a dependência de execução na versão já fixada 0.28.1. Logs de httpx/httpcore são desativados para proteger cabeçalhos e corpos. Homologação real e verificação da URL de callback no console Twitch continuam pendentes.

## D14 — Recuperação de sessão da Missão 02.1 (2026-12-01)

Contexto: um token pode receber 401 antes da expiração estimada. Substitui a política de D13 que condicionava refresh à expiração. Decisão: após 401, renovar uma vez sob o bloqueio existente e validar o novo token. Antes da chamada, persistir marcador de resultado incerto; sucesso grava o par rotacionado e rejeição explícita limpa o marcador. Timeout, 5xx ou resposta inválida deixam o marcador e exigem nova autorização, inclusive após reinício. A Twitch documenta 401 e exemplifica 400 com `Invalid refresh token`; esse exemplo específico é reconhecido, mas qualquer outra mensagem 400 permanece erro de requisição, sem depender da mensagem para tratar erros desconhecidos. 403 e 429 preservam credenciais.

Validação transitória tem backoff exponencial de 30 a 300 segundos; limites da Twitch comunicados em `Ratelimit-Reset` ou `Retry-After` prevalecem mesmo se superiores. A validação regular continua em 55 minutos. Um GET autenticado interno restrito ao host Helix centraliza refresh e não oferece repetição de operações mutáveis. Alternativas rejeitadas: repetir refresh após falha de resultado incerto, ou expor tokens aos módulos consumidores. Nenhuma interação com Twitch real foi realizada.

## D15 — Monitoramento EventSub e Helix (2026-12-01)

Contexto: acompanhar um canal configurável sem antecipar captura. Alternativa: polling isolado, com detecção menos responsiva. Decisão: EventSub WebSocket com reconciliação por Get Streams e fallback em intervalos de 60/30 segundos. As notificações são dicas, não autorização para encerrar diretamente uma sessão; duas observações offline separadas por pelo menos dois segundos, ou uma nova live confirmada, encerram a sessão anterior por observação. Histórico e configuração usam migração SQLite 1; nenhum token é armazenado no banco. Uma nova dependência `websockets==15.0.1` oferece suporte a WebSocket e pong automático. Consequências: confirmação offline pode atrasar e integração real precisa de homologação; o timestamp observado não deve ser confundido com o término real. Resultado incerto de criação de assinatura é reconciliado antes de qualquer nova tentativa.

## D16 — Reativação e contingência da Missão 03.1 (2026-12-01)

Contexto: um registro histórico pré-existente não informa aos futuros consumidores que uma live voltou a ser monitorada. Decisão: emitir `StreamMonitoringActivated` uma vez por ativação ou recuperação confirmada, com identidade estável da live e ID único da ativação; manter `StreamStarted` restrito à primeira observação histórica. Alternativa rejeitada: repetir `StreamStarted`, pois confundiria retomada com nova transmissão. Eventos continuam em memória; consumidores precisam ser idempotentes e a entrega não é persistente.

Falhas de EventSub não encerram o polling Helix quando a autenticação permanece válida; o estado é `DEGRADED`. Recusas ou revogações bloqueiam novas assinaturas até tentativa explícita pelo botão Iniciar, evitando repetição infinita. Uma revogação de autorização provoca validação da sessão antes de concluir que o token é inválido. Perda real de autorização interrompe o supervisor sem declarar fim da live.

## D17 — Buffer circular e reservas da Missão 05.2 (2026-12-01)

Contexto: a captura 05.1 parava ao atingir o limite e usava um índice CSV relido integralmente. Decisão: manter no SQLite (migração 5) a raiz absoluta registrada para cada novo segmento, classificar continuidade por timestamps reais de vídeo e áudio, e eliminar o segmento mais antigo elegível por uma exclusão em duas fases. Registros legados sem raiz conhecida não são atribuídos à configuração atual nem removidos automaticamente. Reservas são leases SQLite limitadas a oito operações, 180 segundos por janela, 360 segundos ativos e dez minutos; a identidade do processo proprietário permite recuperar leases interrompidas, como detalhado em D18. Alternativa rejeitada: confiar apenas em locks em memória, que não protegem contra retenção concorrente ou reinício.

O runner não mantém um CSV nem uma coleção crescente de nomes; avança pelo nome esperado de sequência e usa uma fila de validação de três segmentos. FFprobe e a decodificação completa são processos gerenciados no mesmo Job Object. A captura continua durante a retenção normal; se reservas bloquearem remoção além de uma margem física calculada, ela para explicitamente para limitar o crescimento. A medição de 10 minutos com fonte sintética é específica ao equipamento testado; não constitui uma alegação de desempenho para outros dispositivos. Nenhuma fonte Twitch real é utilizada nesta missão.

## D18 — Identidade segura do proprietário de reservas (2026-12-01)

Contexto: `os.kill(pid, 0)` no Windows pode chamar `TerminateProcess`, então não serve como consulta de existência. Decisão: migração SQLite 6 persiste um ID aleatório da instância e a hora de criação do processo proprietário. No Windows, consultar com `OpenProcess` usando `PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`, `WaitForSingleObject(..., 0)` e `GetProcessTimes`; nunca enviar sinais. Um estado ativo com hora de criação diferente identifica PID reutilizado; somente processos comprovadamente encerrados são recuperados. Se consulta, identidade ou permissão forem indeterminadas, preservar a reserva até o vencimento. Reservas anteriores à migração têm identidade desconhecida e seguem essa política conservadora. Em POSIX, `os.kill(pid, 0)` permanece restrito à ramificação POSIX; quando não há identificador confiável de início, preservar a reserva.


## D19 — Cortes locais e biblioteca unificada (2026-12-01)

A migração SQLite 7 acrescenta os metadados temporais e a fila persistente de renderização à biblioteca existente. Há uma renderização simultânea e cinco trabalhos ativos no máximo. Uma chave idempotente impede duplicação. Reservas persistentes protegem a mídia anterior ao evento imediatamente e são estendidas conforme chegam os segmentos posteriores. A fila renova suas reservas; sucesso, falha e cancelamento as liberam após os processos pararem.

O renderizador recodifica somente a janela selecionada para H.264/AAC, usando FFprobe, validação estrutural e decodificação completa antes da publicação atômica sem sobrescrita. Essa escolha prioriza precisão temporal frente aos limites dos keyframes de stream copy. Cortes ficam na biblioteca com origem LOCAL_CAPTURE e usam os controles existentes de reprodução, aprovação e download.

Metadados validados são persistidos em VALIDATING antes do rename. Após reinício, RENDERING falha sem replay; VALIDATING só é adotado se o arquivo gerenciado publicado tiver tamanho correspondente e estrutura MP4 válida. Cancelamento deixa de ser aceito nesse curto estado final para evitar corrida com a publicação. Não há novos serviços ou dependências. A validação usa exclusivamente mídia sintética local; integração Twitch real permanece pendente.

A proteção de pós-evento não depende do worker de renderização: o registro de cada segmento associa a mídia aos jobs locais pendentes na mesma transação SQLite, antes da retenção. A inserção do job também alcança os segmentos chegados desde a reserva inicial; lacunas são recusadas. Ao atingir o orçamento global das reservas, o job pendente falha explicitamente e libera sua reserva, preservando a captura.


## D20 — Visão local e isolamento do OCR (2026-12-01)

A Missão 06 autoriza dependências locais OpenCV/NumPy/Tesseract e a versão 0.6.0. Foram selecionados os wheels estáveis verificados de OpenCV headless 5.1.0.95, NumPy 2.5.5 e tesserocr 2.13.0, cujo engine Windows é Tesseract 5.5.4. Optou-se pelo binding com runtime incluído para evitar instalação global ou um instalador externo do OCR; o modelo oficial é baixado separadamente com commit e SHA-256 fixados. OCR executa em subprocesso persistente sob ProcessTree, com um thread nativo, limites de protocolo e timeout; não importa as bibliotecas nativas durante a inicialização desativada da aplicação.

FFprobe fornece PTS e índices reais; FFmpeg extrai somente frames amostrados de um segmento reservado. Filas limitadas descartam o material antigo quando há atraso. Detectores ficam independentes da interface e do motor de pontuação futuro. Just Volleyball inicia sem ROI; somente o perfil sintético recebe coordenadas conhecidas. A migração 8 persiste eventos/perfis/progresso sem armazenar frames; SCORE_CHANGED e VISUAL_MARKER são os únicos eventos implementados neste marco. Não existe criação automática de cortes.

O experimento com tessdata_fast rejeitou o zero isolado da fixture sintética. A comparação com o modelo oficial tessdata_best reconheceu esse zero com confiança de 0,91, preservando o limiar do perfil em 0,70. Foi selecionado best, fixado por commit/hash, aceitando maior custo computacional medido na homologação. A avaliação é específica à fixture e não garante todos os dígitos, fontes ou HUDs reais.

## D21 — H01.1: ausência explícita de escopos na Twitch (2026-12-01)

Contexto: a autorização pública PKCE com escopo vazio emitiu tokens válidos, mas `/oauth2/validate` retornou `scopes: null`. O validador pressupunha uma lista e classificava a resposta como incompatível, mantendo a conta indisponível. Decisão: interpretar somente null explícito como `[]`, preservar listas de strings e rejeitar campo ausente ou tipos inválidos. A normalização não concede permissões, não dispensa escopos obrigatórios e não altera identidade, Client ID, expiração, callback ou DPAPI.

Alternativas rejeitadas neste ajuste: acrescentar permissões desnecessárias para obter uma lista não vazia ou substituir PKCE por Device Code. A causa está no contrato de resposta, e ambos os fluxos dependeriam da validação. Foram adicionadas categorias de log fixas para separar falhas de formato, comunicação, identidade, rejeição e erro inesperado, sem dados do provedor. A validação funcional real da recuperação da sessão é registrada em HOMOLOGATION.md; demais etapas permanecem pendentes.

## D22 — 08.1: experimento offline de score e clipes (2026-12-03)

Autorizada geração exploratória antes da revisão humana, usando os eventos H06.4 já
exportados de dois intervalos da mesma sessão. Decisão: pontuar confiabilidade visual,
agrupar em extensão limitada e selecionar sem sobreposição; top-N abaixo de 60 somente
com flag experimental. Não usar SCORE_CHANGED como POINT_SCORED, nem inventar confiança
ou estabilidade ausentes no export. A consequência é ranking conservador com empates;
qualidade esportiva e métricas continuam pendentes. Reutilizar supervisor/validação MP4
com adaptador de VOD isolado, sem adaptar artificialmente a VOD ao banco de captura.
A branch parte do commit H06.4 requerido e o PR será empilhado sobre sua branch, para
expor somente 08.1 e preservar #7/#8/#9. Sem dependências novas, migrações ou UI de produção.

## D23 — 09.1: ponte experimental para clipes ao vivo (2026-12-03)

Contexto: 08.1 classifica eventos H06.4 e renderiza offline; a nova missão precisa testar
automação durante a captura sem publicar clipes. Decisão: conectar o fluxo por serviço
opt-in independente da UI.03, persistir cursor/grupos/estado no SQLite, reutilizar
`LocalClipService.request_event`, e manter captura habilitada com consentimento, buffer
mínimo de 60 s e perfil score calibrado. A janela usa PTS de mídia de ponta a ponta; UTC
fica restrito à ordenação/auditoria dos eventos. Grupos não atravessam transmissão, época
ou timeline group e só fecham após 10 s sem eventos, dentro de uma extensão máxima de 10 s.

O limite normal permanece 60 pontos; qualquer valor inferior a 60 exige a ativação
experimental explícita e nunca é apresentado como qualidade esportiva. Filas e tentativas
são limitadas e persistentes, jobs idempotentes são reconciliados após reinício, e erros
registram somente categorias permitidas. A integração incorpora, via cherry-pick isolado,
somente a correção C.01 de reserva de fronteiras (`62aa6ea399c7060e617f61a8ddef0c4d9c225c80`,
reaplicada como `26034604ea0e1d1fde4fda747d693336bf91f12d` sobre 08.1), necessária ao
contrato existente de reserva. PRs anteriores não são alterados. A consequência é uma
ponte funcional comprovada em fonte sintética; calibração e transmissão real continuam
pendentes. Nenhum dado privado ou dependência nova é introduzido.

## D24 — 09.8: memória de avaliações e modelo adaptativo (2026-12-06)

Contexto: as avaliações humanas da Biblioteca e da análise VOD precisam alimentar uma
memória persistente e um aprendizado local opcional, sem tornar o bot autônomo nem
confundir confiança de OCR com qualidade esportiva. Alternativas: treinar um modelo
pesado ou publicar automaticamente; usar somente `highlight_reviews`; ou manter um
registro aditivo e um reranqueador simples.

Decisão: adotar schema 16 aditivo, com um único exemplo por clipe, histórico de correções,
modelos versionados, estado ativo e anotações manuais de rally. Aprovar/rejeitar continua
em um clique; nota 1–5, categorias e horário de jogada perdida são opcionais. O modelo é
uma regressão logística em Python puro, com ajuste limitado a −20…+20 pontos, aplicado
somente a VOD antes do ranking global existente. Treino usa validação leave-one-VOD-out e
`precision@10/@20`; a ativação exige 8 aprovados, 8 rejeitados, 3 VODs diferentes e
recomendação não inferior ao baseline. A versão é congelada no início de cada job, e
treinar/ativar/reverter é bloqueado durante análise VOD ou bot LIVE. Avaliações LIVE e
clipes sem sinais ficam como legado e não treinam o modelo. O baseline `highlights-1`
continua o padrão e pode ser restaurado sem apagar clipes, avaliações ou modelos.

Consequências: o ganho só pode ser afirmado após avaliação em amostra anotada por VOD;
amostras pequenas são inconclusivas. A migração real do banco em uso exige backup e
autorização. Nenhuma dependência nova, publicação externa ou alteração do motor LIVE é
introduzida.

