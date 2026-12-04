# Missão 09.5 — seleção experimental de destaques durante a live

Situação: em revisão, sem homologação humana nem merge. Pacote 0.6.0 experimental.
Base exata 09.4: `8c075feef771f047f2ad8386de57243f52259b5e`.
Branch isolada `mission/09.5-intelligent-highlights`. Nenhuma atualização da instalação
em uso, acesso Twitch real, cópia de credenciais ou teste com gravações privadas.

## Fluxo de uso

O fluxo continua **INICIAR BOT → live → captura → análise → seleção → MP4 → Biblioteca**.
Não aguarda fim da live nem início/fim manual de partida. Após configurar conta/canal e
perfil OCR, use o mesmo inicializador Windows e o painel Meu bot. O bot começa desligado.

Na seção Seleção experimental de destaques, **Área de jogo, exclusões e áudio** permite
salvar a área normalizada em porcentagem e excluir um retângulo extra, sem editar JSON.
As regiões do perfil OCR são excluídas automaticamente; a API comporta oito exclusões
adicionais e a UI preserva as demais ao editar a primeira. Por padrão usa a área inferior
(abaixo de 25% da imagem), que é uma configuração inicial genérica e precisa ser conferida
contra o layout real. Não é uma ROI homologada de Just Volleyball.

Atividade visual inicia habilitada; **áudio inicia desabilitado** para preservar recursos.
É opcional e pode ser ligado/desligado pelo formulário durante a live sem parar captura,
OCR ou renderização. Salvar análise reinicia somente o histórico estatístico opcional.
A pontuação normal segue 60; abaixo de 60 exige o opt-in experimental existente.

Após a live, abra um clipe na Biblioteca: veja nota de destaque, confiança OCR, continuidade
visual, cobertura de áudio, motivos, duração e estado de revisão. Aprove/rejeite quando
quiser; não há avaliação obrigatória durante o jogo nem treinamento automático.

## Dois conceitos diferentes

- **Confiança de detecção:** o valor OCR, continuidade dos frames observados e cobertura
  amostral de áudio. São medidas diferentes, explicitadas separadamente, e nenhuma é
  uma probabilidade calibrada de boa jogada. Ausência é null, sem inventar confiança.
- **Pontuação de destaque:** estimativa experimental explicável `highlights-1`, 0–100.
  Confiança OCR funciona como filtro; não dá bônus proporcional à relevância.

Somente incrementos unitários confirmados, com confiança OCR >=0,70, abrem candidatos
novos do bot. Reset, incremento múltiplo e leitura de baixa confiança permanecem no
histórico visual e avançam o cursor, sem entrar no agrupamento nem renovar partidas/cotas.
Isso também impede que um reset perto de uma atividade contamine o candidato anterior.
Não se chama incremento de POINT_SCORED: não foram presumidas regras esportivas.

| Evidência efetivamente observada | Contribuição experimental |
|---|---:|
| Incremento confirmado e confiável | 15 |
| Movimento por >=2 s, continuidade >=65%, sem transição recente | 15–25, conforme intensidade normalizada |
| Atividade por >=8 s | +20; possível rally prolongado, não validado |
| Continuidade >=85% dos frames da sequência | +5 |
| Áudio relativo >=2,5 e pico agregado de 0,2–1,5 s, com atividade visual | +10 |
| Empate observado | +5 |
| Troca do último líder observado, inclusive atravessando empate | +8 |
| Três incrementos consecutivos para o mesmo lado | +3 |

Contexto satura em +15. Sem atividade, placar/áudio/contexto não alcançam o limiar normal.
Pico de áudio isolado não abre candidato e não significa reação ou comemoração. Não há
bônus por sinais ausentes, ataque, bloqueio, defesa, vitória, match point ou chat.
Deltas e diferença do placar ficam no contexto; um incremento comum não ganha bônus
adicional só por alterar a diferença. Reinício/lacuna perde contexto não observado.

Os candidatos LIVE_WINDOW novos usam esse modelo; partidas manuais/avaliações antigas
preservam o modelo técnico da 09.3/09.4 e são rotuladas como anteriores. Dados anteriores
não são reclassificados, nem arquivos substituídos. O motor offline anterior permanece
como referência para comparação sobre os mesmos eventos.

## Atividade visual e áudio

`ActivityAnalyzer` recebe os frames RGB do VisionService, na mesma frequência 0,5–6 FPS.
Reduz a no máximo 96×54, aplica a área/máscaras, subtrai a mudança global de brilho e mede
a fração que varia mais de 0,06. Suaviza com constante temporal de 0,7 s. Movimento suave
>=0,035 inicia atividade; tolerância 0,025 mantém continuidade, com cauda quieta até 3 s.
Guarda duração, início estimado, pouca atividade, mudanças bruscas e transições. Mudança
em >65% da área ou brilho global >0,25 suprime a análise por 3 s. Isso reduz alguns menus,
flashes e cortes de câmera, mas não separa de forma confiável todo menu/jogo ou câmera.

Histórico tem 512 resumos, áudio 900 amostras RMS, IDs 256 e um único frame reduzido.
Mudança de transmissão/época/grupo, ordem não crescente ou lacuna >3 s não cria atividade
retroativa. Não há outra captura Twitch nem armazenamento de frames ou áudio novo.
A medição visual tem circuit breaker após três falhas, ou três chamadas consecutivas
acima de 50 ms. Estado fica visível; falha opcional não é tratada como evidência positiva.

Áudio é lido dentro da mesma reserva de segmento já usada pelo FrameExtractor. Um único
FFmpeg adicional por segmento extrai mono 8 kHz, no máximo 6 s/192.000 bytes, com um thread
e prazo de 2 s. Mantidos ProcessTree, validação de caminhos, tamanho, PTS e lease; os
helpers terminam antes de liberar a mídia. O início usa audio_start validado da captura;
somente amostras até o PTS do evento participam da avaliação, sem informação futura.

RMS é calculado em blocos de 100 ms. Baseline é a mediana dos últimos 60 s, excluindo os
3 s recentes, com pelo menos 30 amostras. A janela de reação cobre até 2 s antes do evento.
O piso absoluto evita amplificar silêncio; música constante entra no baseline. O detector
não reconhece o significado de sons e ainda pode confundir efeitos/música variável.
Três falhas consecutivas ou três extrações acima de 0,5 s suspendem áudio nessa execução;
pode ser reconfigurado no painel. Ausência/desativação não impede clipes sustentados pelo
vídeo. Os limites são guardas locais; não garantem desempenho em todo hardware.

`SportsDetector` é apenas um contrato futuro para sinais observados/versionados. Não
existe implementação de eventos semânticos nesta missão.

## Tempo, prioridade e persistência

Reutilizados BotCoordinator, CaptureService, VisionService, ScoreAutomationService,
LocalClipService e Biblioteca. Agrupamento/quiet period de 10 s, ranking dos candidatos
prontos, reserva de vagas, deduplicação, leases, continuidade e idempotência permanecem.
A geração é antecipada durante a live: não se conhecem os melhores momentos futuros.

Duração padrão 30 s, configurável 5–60. O início estimado da atividade pode aumentar o
pré-evento, reduzindo o pós-evento até 0,5 s, sem aumentar a duração. Se a atividade não
cabe, registra truncamento. Se a mídia mais antiga já expirou, ajusta à disponibilidade
e conserva a duração; o renderizador ainda valida todas as fronteiras e lacunas. A janela
não muda depois de reservar envio. Não se promete recuperar mídia fora do buffer.

Mantidos 10 envios por 30 min por padrão, configuráveis na 09.4. Nova janela renova a cota;
reset OCR não faz isso e o bot não para ao esgotar um intervalo. Clipes finais ficam fora
do buffer; nenhuma gravação integral, publicação externa ou troca destrutiva de MP4s.

Migração aditiva 12 acrescenta versão/confianças aos candidatos e highlight_reviews.
Aprovar/rejeitar um clipe novo grava snapshot da avaliação e decisão, atomicamente com
sua revisão; repetir a mesma decisão não duplica evidência. Retenção de 10.000 mudanças
recentes limita metadados de revisão. Não muda pesos, não retreina e não apaga o MP4.

## Protocolo de avaliação real futura

1. Obter autorização específica e anotar vídeos locais fora do Git, sem usar a instalação
   ativa. Separar sessões completas para calibração e avaliação; congelar pesos antes do
   conjunto de avaliação. Não usar o mesmo vídeo para ajustar e medir.
2. O usuário marca intervalos interessantes, início/fim, importância e trechos de menu,
   câmera, música e OCR oculto, antes de ver as escolhas. Registrar também momentos
   comuns para medir falsos positivos; não inferir rótulos esportivos só pelo score.
3. Executar ambos os classificadores sobre os mesmos eventos/PTS e mídia autorizada.
   Associar cada predição/anotação à mesma sessão/época. Guardar latência evento→MP4
   separadamente de atraso de recepção e registrar falhas de buffer/OCR.
4. Correspondência proposta: IoU >=0,5 e um clipe por anotação; medir encontrados,
   perdidos, falsos positivos, duplicatas, recall, precisão temporal e latência. Revisar
   o critério antes da avaliação, sem mudá-lo depois para favorecer o resultado.
5. Revisar MP4s depois da live com Aprovar/Rejeitar e medir aprovados/avaliados, mantendo
   pendentes fora do denominador. Inspecionar se o começo da sequência foi preservado.
6. O utilitário de desenvolvimento `scripts/evaluate_highlights.py annotations.json
   predictions.json` calcula essas métricas, sem ler/alterar vídeos ou acessar Twitch.
   Cada linha/objeto da lista tem session, start, end; predições podem ter score,
   latency_seconds e review APPROVED/REJECTED. Campos ausentes não viram métricas falsas.
   Esse utilitário não faz parte da operação normal do bot e não treina modelos.

Não existem anotações esportivas reais avaliadas nesta missão. Metas de precisão/recall
continuam pendentes; resultados sintéticos abaixo não homologam Just Volleyball.

## Validação e medidas

Ambiente Python 3.12 isolado deste worktree, cópia somente do software/modelo já fixados
do ambiente de desenvolvimento 09.4. Sem dependências novas ou instalação de pacotes.
Imports conferidos no src desta branch. Bancos, mídia e logs de teste em diretórios
somente de teste, fora do Git; instalação real preservada.

Comparação controlada em três cenários de pixels/eventos sintéticos, com confiança OCR
1,0: antes todos recebiam 60; agora ponto comum 15, atividade prolongada 64 e movimento
de menu 15. A 60, o anterior aceita três e o novo apenas um. É verificação dos pesos e
comportamento construído, não uma estimativa de precisão esportiva real.

No integrado nativo, os mesmos eventos OCR reais da fixture tiveram antes 58/58 e agora
18/77 (ponto comum/atividade). A 40, o anterior escolheria ambos e o novo apenas a atividade;
a 60, anterior nenhum e novo um. O MP4 foi produzido com captura ainda CAPTURING,
30,0 s e 539.878 bytes. O reset aos 58 s não contaminou a atividade nem criou partida.

Execução nativa de referência: 69,34 s no exercício (70,64 s pytest), 186 frames,
21,875 CPU s amostrados no conjunto de processos e pico de working set individual
120.098.816 bytes. Análise visual somou 0,13364 s (máximo 34,32 ms, incluindo inicialização)
e áudio 1,25815 s de espera por decodificação. Uma renderização, captura/extração e OCR
ativos; filas/históricos dentro dos limites. Amostragem pode perder helpers curtos;
o pico individual não é memória agregada. Tempo de espera do áudio não é CPU do FFmpeg.

Microbenchmark isolado: 1.000 frames 640×360 sintéticos, 0,642 s wall/0,641 CPU s,
pico de alocações Python ~280 kB e máximo 1,80 ms/chamada após warmup. Exclui OCR,
captura e helpers; tracemalloc não mede toda memória nativa. Não é garantia para outro PC.

Resultados finais, comandos e limites de testes constam no PR. Houve uma primeira
execução integrada que revelou a contaminação por reset, corrigida e revalidada. Uma
falha inicial de preparação do diretório temporário e expectativas de versão da migração
foram corrigidas; não são contadas como testes aprovados.

Não foram homologados esportes, uso Twitch real, sessões de várias horas nativas,
resoluções/layouts reais ou todos os tipos de música/menus. Falsos positivos/perdas reais,
aprovação humana e desempenho no computador de jogo permanecem pendentes. Próximo passo:
revisão do PR e avaliação em vídeos autorizados/anotados, sem merge automático.


## Comandos de validação

No ambiente isolado, com `VOLLEYCUTS_TEST_FFMPEG_DIR` apontando a `.venv/Scripts`,
`VOLLEYCUTS_TESSDATA_DIR` a `.venv/share/tessdata`, PATH com essas ferramentas e
PYTHONUTF8/PYTHONDONTWRITEBYTECODE habilitados:

```text
.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --junitxml=.tmp/mission-09.5/regression-final.xml tests/unit tests/integration/test_score_automation.py tests/integration/test_live_highlights.py tests/integration/test_monitor.py tests/integration/test_clips.py tests/integration/test_vision_http.py tests/integration/test_vision_ocr.py tests/integration/test_capture_http.py tests/integration/test_capture_rendering.py
.venv\Scripts\python.exe -B -m ruff format --check .
.venv\Scripts\python.exe -B -m ruff check --no-cache .
.venv\Scripts\python.exe -B scripts/check_javascript.py
.venv\Scripts\python.exe -B -m pip check
```

O teste integrado específico é `tests/integration/test_live_highlights.py`; os primeiros
ensaios também rodaram com o ambiente de software da 09.4 e PYTHONPATH neste src, antes
da cópia isolada. O nome do módulo integrado foi diferenciado do unitário para permitir
coleta conjunta no pytest padrão. Não foi necessário excluir caches ou mudar a configuração
global. Resultados e MP4s sintéticos ficam em `.tmp/mission-09.5/`, ignorados pelo Git.

Painel validado no navegador em servidor temporário na porta 8095: estado inicial
STOPPED, áudio desabilitado, edição de exclusão/áudio, confirmação de salvamento e
persistência após recarregar, sem iniciar o bot/captura. Servidor de prévia encerrado.
Nenhuma instância real foi acessada para os testes. A suíte completa de endurance e o
soak de dez minutos da 09.4 não foram repetidos; o fixture opt-in desse soak foi adaptado
para incluir atividade sintética, pois pontos comuns agora não devem gerar clipes.


Resultado final: **337 testes distintos aprovados**, zero falhas/erros/ignorados, em
222,76 s, incluindo a integração nativa da 09.5 e regressão nativa da 09.1/09.3. Um
aviso preexistente de depreciação Starlette/AnyIO. O último ajuste para não carregar
sequências/contexto a partir de OCR abaixo de 0,70 passou por **65 testes focados**
(highlights, detector visual e bot), em 18,78 s; repetições não entram no total distinto.
Comando desse lote:

```text
.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/unit/test_highlights.py tests/unit/test_vision_detector.py tests/unit/test_bot.py
```

`ruff format --check` em 121 arquivos, `ruff check --no-cache`, dez blocos/scripts JS
e `pip check` aprovados. A branch base 09.4 remota foi conferida no mesmo commit; seu
worktree permaneceu limpo. A alteração pré-existente em docs/HOMOLOGATION.md do repositório
original foi preservada. Nenhum dado de execução entrou no commit. CI remoto, revisão
humana e homologação real não estão incluídos nesses resultados locais.
