# Missão 09.3 — clipes automáticos pelo painel

Em revisão; interface e seleção durante a partida são experimentais. Base: automação
09.1 em `aa6dcab308e163b312ba15a58e8eb4a8bf017028`. Branch isolada
`mission/09.3-panel-automation`, empilhada sobre `mission/09.1-live-score-automation`.
Não homologa OCR, relevância esportiva nem detecção de início/fim de partidas.

## Uso normal

1. Abra **Clipes automáticos** no painel. Configure pontuação mínima (padrão 60),
   duração (5–60 s) e limite (1–10, padrão 10). Não há edição de JSON.
2. Clique **Iniciar partida**. Nome é opcional. Essa ação não liga os cortes.
   O operador delimita a partida; resets de placar não criam partidas automaticamente.
3. Com captura consentida e detector configurado pelos controles existentes, clique
   **Iniciar cortes automáticos**. Erros indicam em português qual pré-requisito falta.
4. Pontuação menor que 60 requer marcar explicitamente o modo experimental. O score
   expressa evidência técnica do sinal visual, sem garantir qualidade esportiva.
5. Acompanhe estados, candidatos, MP4s gerados, rejeições, erros e vagas utilizadas.
   A atualização ocorre a cada 2 s enquanto a aba está visível. Falha de conexão não
   repete mutações e mostra que o estado não está confirmado; Parar continua disponível.
6. Use **Ver na Biblioteca** para revisar/baixar MP4s. A Biblioteca mostra partida,
   pontuação e estado de revisão em grade, detalhes e lista; filtro de partida inclui
   seus clipes mesmo fora dos 200 registros globais mais recentes.
7. **Parar cortes automáticos** interrompe novas seleções e cancela candidatos ainda
   não enviados. A partida e a cota continuam as mesmas. Trabalhos já enviados terminam.
8. **Encerrar partida** desativa a seleção e cancela os candidatos ainda não enviados.
   Não apaga MP4s nem cancela os jobs já submetidos. Depois, inicie outra partida.

Duração e limite ficam fixos durante uma partida. Pontuação pode ser alterada com
**Salvar preferências**; salvar com a automação desligada não a habilita. O aplicativo
sempre exige ativação explícita e volta com a seleção desativada após reinício.
Não há publicação na Twitch por essa ponte. Não é necessário PowerShell para os controles.

## Seleção e limite

O mesmo motor 08.1/09.1 pontua eventos `SCORE_CHANGED`; o mesmo `LocalClipService`
reserva mídia e gera MP4s. Nenhum motor paralelo foi introduzido.

Entre candidatos prontos, maior score tem prioridade; empates usam ordem temporal e ID.
A supressão de janelas sobrepostas acontece ao reservar o envio, depois de ordenar por
score, usando a duração efetiva de cada candidato. Isso permite priorizar o melhor dos
candidatos conhecidos, sem substituir ou apagar um corte já enviado.

O sistema **não seleciona os dez melhores momentos da partida inteira**: ele gera
cortes durante o jogo e não conhece eventos futuros. Quando a cota termina, candidatos
posteriores são rejeitados, mesmo se tiverem pontuação maior.

A reserva de vaga usa transação SQLite `BEGIN IMMEDIATE` antes de chamar o renderer.
Até 10 envios podem ocupar vagas por partida, incluindo os que falham após submissão.
Essa contagem conservadora evita ultrapassar o limite por uma resposta perdida ou
reinício. `queue_full` comprovado libera a vaga e mantém o backoff existente. Uma falha
depois de reservar o envio não repõe a vaga automaticamente. Nunca apagar um MP4 para
substituí-lo por outro. Limites de disco, cinco render jobs e uma renderização simultânea
continuam sob responsabilidade dos serviços existentes.

A janela usa a duração configurada: até 5 s após o evento (duração/6 em clipes curtos)
e o restante antes dele. O buffer precisa ter pelo menos 60 s ou duração + 15 s, o maior.
Grupos não excedem o pré-evento disponível nem cruzam época/grupo de mídia. A partida
fica associada à primeira transmissão observada; outra transmissão exige outra partida.
As bordas da partida são operacionais: a janela pode conter mídia anterior ao clique
de início, pois o evento usa PTS da captura. Não são timestamps homologados de jogo.

## Persistência e recuperação

A migração aditiva 10 mantém configurações, candidatos e clipes legados; adiciona partidas,
limite e associação/cota/janela por candidato. Ela é transacional e reaplicável. Não
consulta nem copia credenciais. Aplicar apenas ao iniciar a versão nova com a instância
anterior encerrada pelo operador, preservando o diretório de dados e seu backup.

Ao iniciar, somente o opt-in da automação volta a desativado. Partida aberta, limite,
pontuação, duração, vagas e jobs persistem. Candidatos legados ainda não submetidos e
sem partida são cancelados; clipes e jobs legados já enviados permanecem acessíveis.
Jobs submetidos continuam sendo reconciliados mesmo com a seleção desligada.

O estado `SUBMITTING` registra a reserva antes do pedido. Após queda, a recuperação
consulta o job pela chave idempotente: adota o job existente sem renderizar novamente;
se não existe job, libera a vaga e aguarda retomada explícita da mesma partida.
Criar/encerrar partidas é idempotente; repetir o encerramento de uma partida antiga
não desativa uma partida nova. Encerrar não dispara uma nova renderização retroativa.

## Preparação para selecionar ao encerrar

Cada partida registra `selection_policy=LIVE_PRIORITY`; candidatos preservam score,
motivos, eventos, contexto e janela. `ranked_candidates(match_id)` fornece ranking
persistente separado da reserva/submissão. Uma política futura de seleção ao encerrar
pode reutilizar esse contrato e o renderer existente.

Essa política futura também precisará de uma fonte de mídia que cubra a partida inteira
(por exemplo VOD autorizada ou retenção própria limitada). O buffer circular atual não
garante essa cobertura. Não há opção de seleção retroativa habilitada na 09.3.

## Validação e limites

Validação executada exclusivamente com bancos temporários, mocks e mídia sintética.
Amostras reais/OCR do usuário não foram homologados nesta missão. Nenhuma chamada
para iniciar/parar captura da instância existente foi executada, nem seu banco aberto
pela nova versão. Interface conferida em instância isolada na porta 8093.

Testes incluem controles/consentimento experimental, limites sob concorrência, prioridade,
preservação da cota, migração de dados legados, duas fases de recuperação após queda,
fim manual/idempotência, filtro de MP4 antigo, revisão, segurança loopback/Origin e E2E
sintético OCR → score → MP4. Resultados finais constam no PR e no relatório local
`.tmp/mission-09.3/validation.xml`.

Resultado local final: **288 testes aprovados**, zero falhas e zero ignorados, em dois
lotes: 221 testes unitários e de captura/renderização/visão/automação (161,49 s), e 67
testes de compatibilidade de clipes/monitoramento (14,01 s). Inclui renderização sintética
real de MP4 H.264/AAC e captura continuando durante a geração. Um aviso preexistente de
depreciação Starlette/AnyIO. `ruff format --check`, `ruff check --no-cache`, verificação
dos nove scripts JavaScript e `pip check` aprovados. Não foi executada a suíte completa
de endurance; a homologação real continua pendente.
