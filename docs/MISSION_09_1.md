# Missão 09.1 — automação experimental durante lives

**Situação: em revisão; implementação experimental.** A ponte só foi validada com captura sintética, OCR local e FFmpeg. O perfil Just Volleyball continua sujeito à calibração e homologação humana de H06.3/H06.4; não habilitar numa transmissão real antes dessa etapa e de autorização específica.

## Implementação

O serviço `ScoreAutomationService` acompanha o diário persistido pelo `VisionService` e aceita apenas `SCORE_CHANGED` da fonte visual. A automação nasce desativada. A ativação exige consentimento de captura, buffer configurado de no mínimo 60 segundos e um perfil calibrado com regiões `score_a` e `score_b`. O limiar padrão é 60. Valores de 40 a 59 só são aceitos quando `experimental=true` acompanha a ativação. A nota ordena confiabilidade dos sinais disponíveis e não mede qualidade esportiva; eventos não são convertidos em `POINT_SCORED`.

O cursor do diário é reposicionado no último evento existente ao habilitar. Depois disso, o consumidor acompanha os novos IDs. Eventos são agrupados apenas se broadcaster, stream, época e `timeline_group` coincidirem e a distância do PTS desde o primeiro evento não exceder 10 segundos. A seleção espera 10 segundos sem novos eventos. O motor 08.1 calcula e persiste nota, classificação e motivos.

Cada grupo é enviado uma vez a `LocalClipService.request_event`, com uma chave idempotente persistida. A duração é 30 segundos: 25 antes e 5 depois do último evento, sempre usando PTS reais da mídia. O serviço de captura reserva os segmentos, aguarda o trecho posterior e segue as verificações existentes de integridade, áudio, codecs, identidade, época, grupo, lacunas e retenção. O renderizador H.264/AAC verifica probe, estrutura do MP4 e decodificação completa antes de inserir o resultado local como `PENDING_REVIEW`.

A migração SQLite 9 adiciona configuração, cursor, candidatos e eventos de score. Até 25 candidatos ativos ficam na fila da automação. O renderizador conserva seus limites existentes de cinco jobs ativos e uma renderização por vez. A rejeição `queue_full` usa backoff persistido de 1, 2, 4, 8, 16 e até 30 segundos. Candidatos aceitos cujas janelas se sobreponham no mesmo contexto são suprimidos como `duplicate_window`; vence o primeiro aceito porque a automação não olha eventos futuros. Ao reiniciar, grupos pendentes retomam o temporizador de silêncio, pedidos pendentes reutilizam a mesma chave e jobs já enviados são reconciliados pelo ID persistido. Desativar cancela grupos e candidatos ainda não enviados; jobs que já chegaram ao renderizador continuam com seu ciclo normal.

Falhas são expostas por categorias fixas e sanitizadas. A causa detalhada de OCR ou FFmpeg não é incluída em logs ou API. A ponte não cria clipes na Twitch e não muda a UI.03. Os endpoints de estado, configuração e candidatos são cobertos pela proteção loopback já aplicada ao restante da API:

- `GET /api/v1/score-automation/status`
- `GET /api/v1/score-automation/candidates?limit=100`
- `PUT /api/v1/score-automation/config`

## Correção C.01 como dependência

A reserva existente compara segmentos em fronteiras temporais e exige o segmento predecessor quando o pedido começa dentro dele. A nova integração reutiliza `LocalClipService.request_event`; por isso o branch reaplica exclusivamente o commit C.01 `62aa6ea399c7060e617f61a8ddef0c4d9c225c80`, como commit cherry-pick `26034604ea0e1d1fde4fda747d693336bf91f12d` sobre `mission/08.1-score-clips` em `31198e1792ff2105d610f01250cd3dfd7ec7c327`. Não foi incorporada outra alteração do PR #8. PRs #7, #8, #9 e #10 permanecem separados.

## Evidência sintética

O teste `tests/integration/test_score_automation.py` gera localmente um placar sintético, inicia a captura segmentada, deixa o detector H06.4 emitir eventos e só então habilita a automação. O próximo evento confirmado é agrupado e pontuado, atravessa a reserva C.01, aguarda mídia posterior, gera MP4 H.264/AAC de 30 segundos, passa pelo FFprobe e decodifica integralmente com FFmpeg. O teste confere que o candidato anterior à ativação não foi processado, que o evento permanece dentro da janela do MP4 e que a captura continua acrescentando segmentos enquanto o clipe é validado.

Resultado observado: 1 evento selecionado, nota 58/classificação `regular`, 1 evento no grupo, job `READY`, duração 30.000 s, 529,217 bytes e 21 segmentos capturados. Essa evidência comprova o caminho técnico sintético; não valida regiões, OCR, atraso nem qualidade de eventos numa live real.

Testes unitários cobrem automação desligada, descarte do backlog anterior à ativação, deduplicação, agrupamento e separação por contexto/época, persistência do cursor, backoff depois de fila cheia, ativação explícita do limiar experimental e reconciliação de job após reinício. Os testes de captura C.01 exercitam fronteiras e proteção contra retenção concorrente. A regressão final e os resultados exatos constam no PR.

## Homologação manual segura

Antes da próxima transmissão autorizada:

1. Confirmar que os PRs prévios foram homologados e integrados na ordem definida pelo mantenedor; manter #7 e os demais PRs sem alteração durante esta revisão.
2. Calibrar e homologar manualmente o perfil Just Volleyball em uma mídia autorizada. Exigir confiança e estabilidade adequadas para `score_a` e `score_b`, incluindo mudança de cada lado, placar estável, reset, menu, animação/ocultação e ausência de duplicatas. Sem perfil calibrado, o endpoint rejeita a ativação.
3. Iniciar o VolleyCuts no notebook e, nos controles de captura existentes, habilitar captura com consentimento, selecionar pelo menos 60 s de buffer e confirmar que uma live autorizada está capturando. Validar áudio, codecs, espaço livre e estado do buffer.
4. Confirmar que o detector está analisando a sessão e que seu perfil calibrado é o Just Volleyball correto. A automação não faz conversão de UTC para PTS.
5. Consultar o estado. O endereço usa a porta configurada em `VOLLEYCUTS_PORT` (padrão 8000):

   ```powershell
   $base = 'http://127.0.0.1:8000'
   $headers = @{ Origin = $base }
   Invoke-RestMethod "$base/api/v1/score-automation/status"
   ```

6. Só após autorização explícita para o experimento ao vivo, ligar com limiar normal 60:

   ```powershell
   $body = @{ enabled = $true; threshold = 60; experimental = $false } | ConvertTo-Json
   Invoke-RestMethod -Method Put -Uri "$base/api/v1/score-automation/config" `
     -Headers $headers -ContentType 'application/json' -Body $body
   ```

   Não usar um limiar abaixo de 60 na primeira homologação. Se houver autorização posterior para limiar experimental, enviar `experimental=true` explicitamente e registrar esse fato.

7. Durante a live, observar estado e candidatos sem acessar credenciais. Confirmar score, classificação, justificativa, contexto PTS e status do render. Depois de cada job `READY`, abrir a Biblioteca e revisar visualmente áudio, continuidade, placar, momento incluído e limites do corte.
8. Para interromper novas seleções, desativar:

   ```powershell
   $body = @{ enabled = $false; threshold = 60; experimental = $false } | ConvertTo-Json
   Invoke-RestMethod -Method Put -Uri "$base/api/v1/score-automation/config" `
     -Headers $headers -ContentType 'application/json' -Body $body
   ```

   Trabalhos já submetidos ao renderizador terminam ou falham pelas regras existentes; confirme o status deles e libere recursos normalmente.

9. Preservar o relatório local com candidate IDs, PTS, notas, estados e falhas sanitizadas. Não publicar clipes automaticamente. A revisão humana continua obrigatória e a missão permanece em revisão até aprovação.

## Limitações e riscos

- A calibração real de Just Volleyball ainda não está homologada; o `configure` impede ativar com perfil `UNCALIBRATED`.
- O teste cobre uma captura sintética de 60 s e uma geração real local de MP4; não mede endurance de várias horas, carga do notebook nem estabilidade de OCR em uma sessão de jogo.
- O grupo espera 10 s de silêncio e a seleção pode esperar até o evento mais 5 s de mídia posterior; retenção insuficiente, lacunas, falta de espaço ou fim da live produzem falha explícita.
- Em janelas sobrepostas, a primeira candidata aceita é mantida mesmo quando uma mudança posterior teria score maior; isso evita renderização duplicada sem olhar para eventos futuros.
- A fila de score limitada a 25 pode marcar novos candidatos `queue_full` durante sobrecarga; reenvios a uma fila de renderização cheia são adiados com backoff. Os limites do capturador são preservados.
- Mudanças de placar, resets e leituras erradas continuam sujeitos aos limites de H06.4 e da calibração; não há validação esportiva automática nem caminho de `POINT_SCORED`.
- A recuperação de job é persistente e idempotente, mas uma queda abrupta do processo e disco cheio devem ser observados na homologação real antes de considerar o recurso pronto para uso contínuo.
