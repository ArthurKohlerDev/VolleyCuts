# Missão 09.4 — bot autônomo para lives

Situação: implementação experimental em revisão, sem merge nem homologação humana.
Versão do pacote: 0.6.0; base 09.3 `2103fc29029563dc75cee975c13a0dc9de72221a`.
Branch `mission/09.4-autonomous-bot`, PR empilhado sobre a 09.3.

## Operação normal

Após a preparação inicial do Python e ferramentas já previstos no projeto:

1. No Windows, dê dois cliques em **Iniciar VolleyCuts.cmd**, na raiz do projeto.
   O inicializador abre o painel, sem comandos digitados. Se a instância compatível
   já estiver aberta, reutiliza o painel. Uma porta ocupada por outro programa não
   é liberada à força. Não é um instalador nem inclui início automático com Windows.
2. Na primeira configuração, conecte pessoalmente a Twitch, escolha o canal e salve
   um perfil de placar calibrado com `score_a` e `score_b`. Esses controles continuam
   na **Área avançada**; o bot não inventa coordenadas, leituras ou consentimento.
   O perfil sintético de fixture é recusado no bot normal; os testes o habilitam
   somente por injeção de dependência interna, sem opção correspondente na API.
3. Em **Meu bot**, confirme a captura local e clique **INICIAR BOT**. Consentimento
   previamente salvo é respeitado. Não precisa ligar captura/OCR/cortes separadamente.
4. Se a live estiver offline, o bot aguarda. Quando estiver online, usa seu ID estável,
   recebe a mídia, inicia o perfil salvo, aquece o buffer e só então habilita a seleção.
5. Jogue normalmente. O painel mostra online/offline, estado do bot, clipes gerados,
   pendentes, última falha e acesso à Biblioteca. Os MP4s são locais, para revisão.
6. Ao terminar, **PARAR BOT** desliga seleção e módulos que o próprio bot iniciou.
   Capturas e monitores preexistentes, iniciados fora dele, são preservados. Um fim de
   transmissão confirmado também encerra o bot. Jobs já submetidos seguem o ciclo local;
   falta de pós-evento pode gerar falha explícita, sem apagar MP4s prontos.

O bot volta **STOPPED** após reiniciar o aplicativo. Um novo clique retoma a mesma live
com sua identidade e cota preservadas; não é preciso iniciar partidas ou módulos à mão.
Os controles técnicos de mutação ficam bloqueados enquanto o bot está ligado, evitando
disputa entre o coordenador e os botões avançados. As consultas de diagnóstico continuam.

## Inicializador e dados

O atalho usa `pythonw` apenas no bootstrap e inicia o backend com o `python.exe` da
mesma `.venv`, janela oculta e stdin/stdout/stderr apropriados. Isso mantém pipes binários
válidos nos processos Streamlink/OCR, sem depender de console aberto. Os argumentos são
explícitos; não há shell montado a partir de entradas do painel.

O destino padrão é `%LOCALAPPDATA%\VolleyCuts\app\data` e `app\logs`, estável por usuário.
Nenhuma credencial, banco, perfil ou vídeo de outra instalação é copiado automaticamente.
Uma instalação anterior pode escolher seu diretório de dados em uma atualização planejada,
com backup e a instância anterior encerrada pelo operador. O launcher respeita as variáveis
avançadas existentes de diretórios/porta, sempre em loopback. Não houve atualização da
instalação real nesta missão.

## Coordenador e identidade

`BotCoordinator` reutiliza `MonitorSupervisor`, `CaptureService`, `VisionService`,
`ScoreAutomationService`, `LocalClipService` e a Biblioteca. Não há outro receptor,
renderizador ou classificador. O monitor Twitch existente continua responsável por
Helix/EventSub, deduplicação, reconciliação e confirmação de offline.

```mermaid
stateDiagram-v2
    STOPPED --> WAITING_LIVE: início explícito e pré-requisitos
    WAITING_LIVE --> STARTING: live confirmada por ID
    STARTING --> RUNNING: captura / OCR / buffer prontos
    RUNNING --> RECOVERING: interrupção ou falha
    RECOVERING --> RUNNING: recuperação dentro dos limites
    RUNNING --> STOPPED: fim confirmado ou parada
    WAITING_LIVE --> STOPPED: parada
    STARTING --> STOPPED: parada
    RECOVERING --> STOPPED: parada
```

A migração aditiva 11 acrescenta `bot_config`, `bot_runs` e associação explícita de
intervalos a uma live. Há unicidade por `(broadcaster_id, stream_id)`. Reconectar à mesma
transmissão não cria outro run; jobs continuam idempotentes pelo contrato 09.1/09.3.
Uma nova transmissão confirmada recebe outro run. Ownership persistido permite desligar
somente os módulos do bot e limpar seus flags de ciclo de vida antes de iniciar workers
após queda do aplicativo. Preferências, consentimento, perfis, clipes e cotas permanecem.

## Volume e partidas

Não foram encontrados sinais homologados suficientes para delimitar partidas. Os sinais
disponíveis são `SCORE_CHANGED` e `VISUAL_MARKER`; um reset pode ser menu, erro, set ou
partida. Ele não redefine cotas e não é tratado como prova de nova partida.

Normalmente o bot usa **até 10 envios por intervalo de 30 minutos**, configurável de
1–10 envios e 5–120 minutos. A interface identifica expressamente essa política provisória
**por tempo, não por partida**. A preferência manual de até dez por partida da 09.3
permanece na área avançada, sem ser apresentada como detecção automática.

Ao virar o intervalo, a cota reabre automaticamente e a live continua. Não há cota global
que encerre os cortes depois dos dez primeiros. A âncora, parâmetros e maior índice do
intervalo persistem: reiniciar, reconectar ou atrasar o relógio não renova a cota antiga.
Novas preferências de volume valem para a próxima live; retomar a mesma mantém os valores.
As janelas usam relógio para controle de volume, sem converter UTC em PTS de vídeo.

Cada intervalo usa o ledger da 09.3 (`scope_kind=LIVE_WINDOW`), preservando prioridade por
score entre candidatos conhecidos, reserva transacional de vagas, deduplicação e backoff.
Falhas após submissão consomem vaga conservadoramente. Não há promessa de melhores jogadas
esportivas nem de dez melhores momentos globais; nenhum detector de ataque, bloqueio ou
rally foi criado. Pontuação abaixo de 60 continua exigindo opt-in experimental explícito.

## Investigação de frame_extraction_failed

Não foram usados banco, instalação em execução, credenciais, logs ou arquivos da live
real para reproduzir o problema. A causa histórica exata não está comprovada. A análise
estática e os testes sintéticos identificaram dois caminhos concretos:

1. O extrator reservava por intervalo e exigia um único segmento. Sobreposições pequenas
   de PTS aceitas pela continuidade podem incluir também o vizinho. O teste reproduz
   uma reserva de dois segmentos com sobreposição de 0,333 ms; o extrator antigo a
   recusava como ambígua e o serviço mascarava a categoria como falha genérica.
2. O índice de análise é um snapshot; a retenção pode retirar um segmento antes da
   reserva. Essa expiração esperada também era mascarada como falha genérica.

Correção: `reserve_segment(id)` seleciona e fixa atomicamente exatamente o segmento
decodificado, sob a mesma exclusão transacional da retenção. Não altera a reserva por
janela usada pelos clipes. Mantém validação de raiz/caminho, tamanho, PTS, limite de
saída, lease e encerramento dos helpers antes de liberar a proteção.

Expiração passa a ser descarte esperado, com contador próprio, sem reiniciar OCR.
Falhas reais preservam fase/categoria: probe/decode, timeout, metadados, processo e
reserva. FFprobe/FFmpeg continuam com prazos de 10/15 s; stderr permanece limitado e
não é publicado. Não se elevaram timeouts para esconder falhas.

O decode/OCR usa tentativas consecutivas limitadas e espera crescente. O coordenador
permite até três acionamentos por módulo com backoff 2/4/8 s; o orçamento só é renovado
após 60 s estáveis e progresso suficiente. Erro permanente bloqueia novas seleções e
mostra ação necessária, mantendo a captura. Parar/iniciar é uma retomada explícita,
sem loops ilimitados de restart. Falta de progresso por 60 s também é supervisionada.

O aquecimento do buffer evita consumir uma vaga com um evento cujo pré-evento ainda
não existe. Se o buffer não consegue cobrir a janela, a orientação aponta continuidade,
bytes e duração; não se insiste em renderizar trechos indisponíveis.

## Recursos e preservação

Buffer circular e limites de disco existentes são preservados; não há gravação integral.
As filas de captura, frames, score e renderização continuam limitadas. Os MP4s finais
ficam na raiz gerenciada de clipes, fora do buffer, com revisão/download existentes.
Falha de OCR não chama parada da captura. Uma parada parcial tenta encerrar os outros
módulos próprios e permite repetir PARAR BOT, sem apagar resultados.

## Evidências e limites da validação

Ambiente Python 3.12 independente em `.venv` deste worktree, com cópia somente das
bibliotecas/binários/modelo das versões já fixadas. Sem dependências novas, execução da
instalação real, dados/credenciais reais ou acesso Twitch nos testes. Imports e ferramentas
apontam para o ambiente isolado. Evidências ficam em `.tmp/mission-09.4/`, fora do Git.

- Testes unitários e de integração: estados antes/depois da live, início automático,
  consentimento/perfil, reconexão, restart, ownership, falhas limitadas, fila/disco,
  preservação, HTTP/Origin, interface DOM e launcher Windows.
- Oito horas **lógicas aceleradas**: 96 intervalos com geração contínua e cota preservada;
  não equivalem a oito horas de mídia/CPU reais. Os arquivos dessa prova são sentinelas.
- Mais de dez mil frames/itens **simulados** verificam que segmentos expirados não
  deixam o decoder preso em DEGRADED e que as filas permanecem limitadas.
- Soak nativo: **600 s de mídia sintética**, 618,53 s medidos no exercício (619,78 s no
  pytest), **1.782 frames contabilizados**, **2 MP4s READY**, **uma inicialização de
  captura**. Injetadas três falhas OCR e um timeout de extração; houve retorno a RUNNING,
  retenção circular e geração após reabrir a cota. MP4s preservados após PARAR BOT.
- Painel conferido no navegador contra servidor isolado: estado inicial desligado,
  orientação de Twitch ausente e preferências de volume salvas sem API/JSON pelo operador.

Não se alegam precisão de reconhecimento de Just Volleyball, qualidade esportiva,
homologação real, endurance de várias horas em tempo real ou recuperação de banco
corrompido. A experiência de abertura Windows usa o ambiente pré-configurado; instalação
limpa/distribuição completa continuam em missão própria. Não houve merge ou mudança dos
PRs anteriores. Resultado final e comandos de validação constam no PR em rascunho.


## Resultado final e reprodução

**323 testes distintos aprovados**: 322 na regressão (155,36 s) e um soak nativo
(619,78 s de execução pytest), zero falhas/ignorados nesses lotes finais. O aviso de
depreciação Starlette/AnyIO é preexistente. Ajustes finais de parada parcial, launcher
e rotulagem foram revalidados em 28 casos focados e nos cinco casos DOM/operacionais;
essas repetições não são somadas ao total distinto. Uma expectativa do teste DOM de
controles avançados foi corrigida para atualizar o snapshot antes de simular desconexão.

Com Python 3.12 e ferramentas/modelo do ambiente isolado disponíveis no PATH e nas
variáveis `VOLLEYCUTS_TEST_FFMPEG_DIR` / `VOLLEYCUTS_TESSDATA_DIR`, foram executados:

```text
.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --junitxml=.tmp/mission-09.4/regression-final.xml tests/unit tests/integration/test_score_automation.py tests/integration/test_monitor.py tests/integration/test_clips.py tests/integration/test_vision_http.py tests/integration/test_vision_ocr.py tests/integration/test_capture_http.py tests/integration/test_capture_rendering.py
```

O soak é opt-in: `VOLLEYCUTS_BOT_SOAK=1` e `VOLLEYCUTS_BOT_SOAK_SECONDS=600` somente no
ambiente de testes. O fixture injeta monitor Twitch simulado e captura sintética no
serviço existente, sem conexão real:

```text
.venv\Scripts\python.exe -B -m pytest -q -s -p no:cacheprovider --basetemp=.tmp/mission-09.4/native-soak-final --junitxml=.tmp/mission-09.4/soak.xml tests/integration/test_bot_soak.py
.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/unit/test_bot.py tests/unit/test_bot_http_launcher.py tests/unit/test_operations.py
.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/unit/test_operations.py
.venv\Scripts\python.exe -B -m ruff format --check .
.venv\Scripts\python.exe -B -m ruff check --no-cache .
.venv\Scripts\python.exe -B scripts/check_javascript.py
.venv\Scripts\python.exe -B -m pip check
```

Formatação (114 arquivos), lint, dez blocos/scripts JavaScript e dependências aprovados.
A suíte completa de endurance não foi executada. O próximo passo é revisar este PR e,
com configuração/calibração própria e autorização específica, homologar uma live real
em instalação preparada pelo operador. Esta missão não inicia nem altera a instância real.
