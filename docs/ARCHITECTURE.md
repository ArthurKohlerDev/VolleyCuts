# Arquitetura técnica proposta

## Complemento 09.7.1 — origem Twitch em duas fases

Worker separado usa Streamlink 8.6.3 e transporte TLS com IP público fixado. Manifestos,
URLs e tokens de reprodução permanecem no worker. O coordenador percorre todos os
segmentos, reutilizando visão/ranking 09.7, e persiste tempos/hashes na migração 15.
Após EOF, recupera somente as janelas selecionadas, verifica identidade e bytes,
normaliza sem recodificar e usa clips.vod/Biblioteca/destino 09.6. MP4 local e LIVE
permanecem independentes. [Contratos e prova real](MISSION_09_7_1.md).

## Extensão 09.7 — análise global de gravação local

VodService lê MP4 autorizado em blocos limitados, reutiliza OCR/VisualDetector/atividade
e highlights-1 e só seleciona após EOF. VodRepository persiste jobs/candidatos e os MP4s
na Biblioteca existente; migração 14. Origem local, destino 09.6 por snapshot, um job,
uma renderização e exclusão mútua com LIVE. Twitch Get Videos consulta metadados;
acesso direto à mídia permanece desabilitado por falta de adaptador temporal/restrito
validado. Contratos e evidências: [MISSION_09_7.md](MISSION_09_7.md).

## Extensão 09.6 — armazenamento local por job

LocalClipService tem preferência SQLite independente de clipes oficiais. Destino, limite,
reserva livre e identidade do volume são capturados no envio. Renderer/recuperação usam
o snapshot, e a Biblioteca mantém caminhos históricos. Alteração bloqueada com jobs
ativos; unidade indisponível não causa fallback. Migração aditiva 13 e seletor Win32
supervisionado: [MISSION_09_6.md](MISSION_09_6.md).


## Extensão 09.5 — relevância experimental durante a live

ActivityAnalyzer reutiliza frames amostrados e PCM opcional sob a mesma reserva de
segmento. Resumos limitados acompanham SCORE_CHANGED; highlights-1 separa confiança de
relevância e só afeta novos candidatos LIVE_WINDOW. Renderer, cotas e idempotência são
os existentes. Migração 12 preserva avaliações antigas e registra revisão humana, sem
treinamento automático. Contratos, pesos, falhas e evidências em [MISSION_09_5.md](MISSION_09_5.md).


## Extensão 09.4 — coordenação autônoma

`BotCoordinator` gerencia a intenção opt-in, espera por live e a ativação sequencial de
Monitor/Capture/Vision/Scoring existentes, sem outro motor de mídia. Identidade persistida
por ID Twitch e intervalos provisórios de volume substituem partidas manuais no uso normal.
O estágio STARTING exige mídia pré-evento; RECOVERING aplica orçamento/backoff limitados.
Ownership permite parar somente módulos próprios e retomar cotas sem duplicar jobs.
O decoder fixa segmentos por ID atomicamente com a retenção. Fluxo, evidências, causas
prováveis e limitações: [MISSION_09_4.md](MISSION_09_4.md).

## Extensão 09.3 — partidas e controle pelo painel

A UI usa a API `score-automation` existente. Partidas manuais persistidas delimitam a
cota (1–10) e a duração; reservas transacionais precedem a chamada idempotente ao
mesmo `LocalClipService`. O score prioriza candidatos prontos, sem substituir MP4s
já enviados. Após reinício, seleção volta desativada, mas partidas, vagas e jobs são
recuperados. Ranking e política de seleção ficam separados da submissão para uma
futura seleção ao encerrar, que exigirá mídia cobrindo a partida inteira. Contratos,
limitações e recuperação: [MISSION_09_3.md](MISSION_09_3.md).

## Visão
Monólito modular Python, com workers locais desacoplados para captura, análise e edição; FastAPI serve painel HTML/CSS/JS e API local. SQLite guarda metadados; mídia em arquivos. Sem servidor externo obrigatório.

```mermaid
flowchart TD
 T[Twitch Helix e EventSub] --> S[Supervisor de sessão]
 L[Live acessível] --> C[Streamlink e FFmpeg]
 S --> C
 C --> B[Buffer segmentado]
 C --> D[Detectores de jogo e áudio]
 T --> H[Chat opcional]
 D --> E[Score e agrupamento]
 H --> E
 E --> M[Gerenciador de cortes]
 B --> M
 M --> A[Clip oficial opcional]
 A --> J[Fila de edição]
 M --> J
 J --> F[FFmpeg e Faster-Whisper]
 F --> R[Biblioteca local]
 R --> U[Painel de revisão]
 U --> X[Exportação]
```

## Estrutura planejada
src/volleycuts/{core,twitch,capture,detection,scoring,clips,editing,transcription,storage,web,games/just_volleyball}; tests/{unit,integration,fixtures}; docs; scripts; assets; .github/workflows. pyproject.toml e .env.example (somente exemplos não secretos) serão criados na missão autorizada.

## Contratos
- SessionSupervisor: canal resolvido por ID, sessão por stream_id, estados desativado/aguardando/conectando/monitorando/reconectando/finalizando/erro. Processamento de fila é estado independente.
- MediaSource: fornece segmentos com PTS, intervalo monotônico, qualidade e indicador de lacuna; Streamlink é adaptador de recepção, não API oficial Twitch. Não contornar controles de acesso.
- GameDetector: recebe frames amostrados e contexto; emite evento (tipo, timestamp, confiança, detector_version, evidência).
- ScoreEngine: combina sinais independentes por janela e emite candidato com justificativa e score.
- ClipManager: reserva segmentos pré/pós-evento, gera original local, opcionalmente solicita clip Twitch; persiste identificadores e estado; não promete mesma janela se API for imprecisa.
- Editor: jobs persistidos, renderização temporária e rename atômico; originais imutáveis, derivados versionados.
- Storage: SQLite com migrações, transações, IDs estáveis; tabela de sessões, eventos, candidatos, clipes, jobs e configurações não secretas.

## Relógios e falhas
PTS do vídeo é a referência do recorte local; UTC para auditoria; relógio monotônico para duração. Mapear offsets do VOD apenas quando comprovadamente alinhados; medir atraso HLS, sinalizar descontinuidades e evitar cortes que atravessem lacunas. Não usar hora de detecção como offset VOD. EventSub duplicado deve ser deduplicado. Jobs possuem estados pending/running/succeeded/failed/canceled e recuperação após reinício. Solicitações externas de resultado incerto não devem ser repetidas cegamente.

## Recursos e armazenamento
Segmentos rotativos com limite em bytes e duração; pin enquanto um corte depende deles. Cache separado de originais e exportações; limpeza somente de arquivos gerenciados, sem seguir caminhos arbitrários. Ao atingir limite, suspender novas tarefas e informar usuário; nunca excluir cortes aprovados automaticamente. Captura com prioridade, análise amostrada, fila limitada e uma renderização inicialmente. Adiar transcrição/edição em sobrecarga.

## Stack proposta
Python, FastAPI, Streamlink, FFmpeg, OpenCV, Tesseract, SQLite, Pytest, GitHub Actions; Faster-Whisper para transcrição e ONNX Runtime apenas se modelo justificar. Avaliar compatibilidade e licenças na seleção de versões; não incorporar binários/modelos sem licença adequada. Sem inferência paga obrigatória.

## Fundação do monitoramento 0.3.0 — em revisão

`MonitorSupervisor` mantém estados operacionais e estado da live separados, serializa configuração e reconciliação e emite eventos internos para fases futuras. `EventSub` controla sockets, keepalive, deduplicação e handoff; notificações provocam consulta Helix, que decide o histórico. A primeira migração SQLite transacional cria apenas `monitor_config` e `stream_sessions`. Encerramento registrado é uma observação local, não timestamp exato da Twitch. Nenhum módulo de captura é iniciado.

## Estabilização 03.1 — em revisão

O histórico identifica uma transmissão por `(broadcaster_id, stream_id)`, enquanto `StreamMonitoringActivated` indica uma ativação da observação atual. Uma nova ativação tem `activation_id` próprio e não representa início ou fim da live; consumidores devem deduplicar por ID de ativação e decidir pela identidade estável da transmissão se já possuem trabalho em andamento. Reinício, retomada e recuperação podem gerar nova ativação para a mesma live. Eventos são em memória, sem garantia de entrega persistente.

Sem EventSub, o supervisor continua consultando Helix e informa `DEGRADED`. Após recusa ou revogação, uma nova tentativa EventSub depende de ação explícita do usuário. A perda efetiva da autorização encerra a observação sem registrar fim da live.


## Extração local 05.3 — em revisão

`LocalClipService` consome a linha temporal validada pelo `CaptureService` e mantém uma fila SQLite limitada, independente da criação oficial na Twitch. Janelas anteriores ao evento são reservadas imediatamente; a mesma reserva é estendida para receber mídia posterior. Um worker renderiza uma janela por vez e renova a proteção até encerrar os processos. `RenderJobRepository` atualiza o job e sua entrada na biblioteca `clips` em transações. A origem distingue `LOCAL_CAPTURE` de `TWITCH_OFFICIAL`; os endpoints de mídia, revisão e download são compartilhados. Migração 7 preserva os registros anteriores. O arquivo temporário passa por probe e decodificação antes do rename; reinício recupera publicações validadas ou falha trabalhos interrompidos sem replay.


## Motor visual 0.6.0 — em revisão

`VisionService` mantém produtores independentes da captura: consulta no máximo três segmentos recentes, enfileira até dois para extração e mantém uma fila de seis frames por padrão (máximo doze). Quando atrasado, descarta material antigo; segmentos em fila não ficam reservados. `FrameExtractor` adquire uma reserva antes de abrir o arquivo gerenciado, consulta PTS com FFprobe, decodifica índices selecionados com FFmpeg e encerra os helpers antes de liberar a reserva. O OCR recebe apenas pixels em memória e nunca abre outra transmissão.

`OCRProcess` controla um processo Python persistente sob o ProcessTree existente. O protocolo possui limites de entrada/saída, prazo de inicialização e prazo por frame. OpenCV e Tesseract trabalham com um thread nativo. `processing` produz observações de ROIs normalizadas; `VisualDetector` confirma transições por PTS e retorna contratos `VisualEvent`, sem depender da interface ou de cortes. A API e a interface provisória consomem esse serviço. A futura Missão 08 poderá consumir os eventos persistidos e seus IDs, sem lógica de score implementada nesta missão.

A migração SQLite 8 acrescenta perfis, configuração, watermark e eventos. O watermark revisita apenas os frames não confirmados do último segmento ao retomar; IDs determinísticos deduplicam eventos. O estado temporal do detector é conservador e volátil: nova execução/contexto estabelece outra referência e não infere pontos durante ausência de mídia. Imagens não são persistidas. A calibração mantém no máximo um frame de prévia e um frame recente em memória; a prévia tem token de sessenta segundos e é invalidada ao parar ou reconfigurar.

## 08.1 — classificação e renderização offline experimental

`scoring.engine` implementa pontuação explicável e seleção desacopladas do detector.
`scoring.offline` adapta o export H06.4 e coordena `clips.vod`, que reutiliza ProcessTree e
validação estrutural de MP4, sem banco ou serviços de captura. O resultado é uma biblioteca
HTML e índices locais isolados. A integração com a fila persistente/live permanece futura.
Consultar [MISSION_08_1.md](MISSION_08_1.md).

## 09.1 — automação local durante a captura experimental

`ScoreAutomationService` consome somente eventos `SCORE_CHANGED` persistidos pelo
`VisionService`. A ponte permanece desativada por padrão e expõe configuração e estado
pela API loopback; a UI.03 não muda. Um acionamento explícito exige consentimento de
captura, buffer configurado de pelo menos 60 s e perfil OCR calibrado com `score_a` e
`score_b`. Limiares abaixo de 60 exigem também a opção experimental explícita.

Eventos são agrupados por identidade de transmissão, época e grupo temporal, com no
máximo 10 s entre o primeiro e o último PTS e 10 s de silêncio antes da seleção. O score
e seus motivos vêm do motor 08.1. A nota expressa evidência técnica do sinal visual, não
qualidade esportiva; `SCORE_CHANGED` não é convertido em `POINT_SCORED`.

Cada grupo solicita a janela local de 30 s (25 s antes e 5 s após o último evento) por
`LocalClipService.request_event`, usando exclusivamente os PTS capturados. O serviço
existente reserva e protege segmentos, espera mídia posterior, recusa lacunas e limites
de retenção e publica somente MP4 validado para revisão. Chaves estáveis, cursor,
candidatos, estado dos jobs e atrasos de fila persistem no SQLite (migração 9), permitindo
retomar sem criar outro job. Filas de score limitam 25 candidatos ativos; o renderizador
mantém seu limite de cinco jobs e uma renderização simultânea. Rejeições e falhas ficam
com categorias sanitizadas. Candidatos selecionados com janelas sobrepostas no mesmo
contexto de mídia são deduplicados; a primeira janela aceita vence, sem olhar eventos futuros.

O experimento não publica na Twitch. Homologação desta ponte usa captura sintética com
OCR e FFmpeg locais; uso em transmissão depende ainda da calibração humana do HUD, de
consentimento específico e de homologação do hardware e da captura contínua.
