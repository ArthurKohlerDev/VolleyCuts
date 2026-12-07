## UI.03 — em revisão

## Não lançado — C.01 (em revisão)

- Corrige a seleção de segmentos quando o início de um corte cai entre timestamps de segmentos consecutivos; mantém validação de continuidade e proteção contra retenção.

## Não lançado — H06.4 (em revisão)

- Preserva temporariamente a referência de placar durante ocultações curtas, com expiração por PTS e confirmação temporal.

- Biblioteca local unificada com filtros, ordenação, visualizações em grade/lista, contagens dos registros recentes e detalhes selecionados, consumindo somente a API existente (limite de 200).
- Reprodução local sob demanda com player único; estados e ações existentes com configuração oficial recolhida, sem alterações do motor ou dependências.
- Comparação estrutural com as páginas 03 e 09 de Desing/VolleyCuts.pen registrada em docs/UI.md.

# Changelog

## Não lançado — Missão 09.8 (experimental, em revisão)

- Memória SQLite aditiva (schema 16) para avaliações humanas, revisões, modelos, estado
  ativo e anotações manuais de rally; `highlight_reviews` e registros anteriores preservados.
- Aprovar/rejeitar mantido em um clique, com nota 1–5, categorias, observação e horário de
  jogada perdida opcionais; correção atualiza um único exemplo e mantém histórico.
- Modelo adaptativo opcional somente para VOD, regressão logística local com ajuste
  limitado a −20…+20, versão congelada por job, validação leave-one-VOD-out e ativação
  manual condicionada a 8 aprovados, 8 rejeitados, 3 VODs e resultado não inferior ao
  baseline. Retorno ao baseline não apaga clipes nem avaliações.
- Página “Memória do bot” e controles de revisão na Biblioteca; motor LIVE, sessão ativa e
  banco em uso não foram alterados. Testes sintéticos: 385 unitários e 168 de integração
  aprovados; nenhuma melhoria esportiva real homologada.

## Não lançado — Complemento 09.7.1 (em revisão)

- Acesso direto a VOD pública autorizada via Streamlink fixado, transporte restrito com
  IP público fixado/TLS, worker isolado e URLs efêmeras somente em memória.
- Análise sequencial completa em segmentos e ranking 09.7 reutilizado; recuperação das
  janelas por identidade/hashes, normalização temporária com codecs preservados e MP4s
  na Biblioteca com origem VOD Twitch. Migração aditiva 15.
- Limites de rede/disco/processos, cancelamento e recuperação de temporários próprios;
  caminho MP4 local preservado. Prova temporal real e scan integral de 5h55 aprovados:
  526 candidatos, dez MP4s de 30 s e Biblioteca/HTTP/hashes/PTS/A-V conferidos.
- Relógio do sampler preservado em mudança interna de resolução; CI do código com
  566 testes aprovados e um soak opcional ignorado. Sem homologação OAuth/esportiva ou merge.

## Não lançado — Missão 09.7 (experimental)

- Painel de análise global de MP4 local autorizado: OCR, ActivityAnalyzer e highlights-1,
  ranking após leitura integral amostrada, deduplicação, até 20 MP4s e Biblioteca existente.
- Consulta oficial de metadados Twitch com domínio/ID/conta validados. Acesso direto à
  mídia continua indisponível e é informado explicitamente; alternativa local funcional.
- Migração aditiva 14, tarefas/candidatos persistidos, cancelamento e recuperação de
  publicação, idempotência e repetição intencional, limites e exclusão mútua com LIVE.
- Destino/quota/volume da 09.6 preservados por job; sem apagar ou sobrescrever MP4s antigos.

## Não lançado — Missão 09.6 (experimental)

- Pasta de clipes locais no painel, seletor Windows, espaço/limites e preferência SQLite
  independente da Twitch. Novos jobs preservam destino e orçamento de envio.
- Renderer/recuperação usam raízes dos próprios jobs; histórico da Biblioteca preservado,
  validação de unidade/permissões/capacidade e ausência de fallback silencioso.
- Migração aditiva 13, bloqueio de alteração com fila ativa e adoção de VALIDATING após
  retorno do HD, sem apagar MP4s publicados ou gravar a live inteira.

## Não lançado — Missão 09.5 (experimental)

- Destaque explicado separadamente de confiança OCR, atividade em frames existentes,
  áudio opcional limitado e contexto, mantendo cortes durante a live e cotas da 09.4.
- Janela adaptada à atividade/duração/mídia e reset excluído de grupos de destaque.
- Preferências visuais/áudio no painel e confiança/motivos na Biblioteca; revisão
  persistida para avaliação futura, sem treinamento ou alegação de precisão real.
- Migração aditiva 12 e protocolo/utilitário de avaliação anotada.

## Não lançado — Missão 09.4 (experimental)

- Coordenador opt-in e painel INICIAR/PARAR BOT sobre os serviços existentes, com
  espera por live, aquecimento do buffer, recuperação limitada e ownership persistente.
- Controle provisório de volume por intervalos ao longo da live; sem delimitação
  automática homologada de partidas ou alegação de relevância esportiva.
- Reserva atômica do segmento visual por ID, expiração distinta de falha e diagnóstico
  de probe/decode/timeout, preservando captura e MP4s.
- Abertura Windows por duplo clique, backend sem janela e pipes binários preservados.

## Não lançado — Missão 09.3 (experimental)

- Controles de clipes automáticos no painel, com partida manual, pontuação, duração,
  opt-in experimental, limite persistente de até dez envios e contadores.
- Prioridade por score entre candidatos disponíveis, recuperação idempotente e
  pontuação/partida com acesso direto aos MP4s na Biblioteca. Sem seleção retrospectiva.

## Não lançado — Missão 09.1 (experimental)

- Ponte opt-in entre `SCORE_CHANGED`, score 08.1 e renderização local por PTS, com estado persistente, deduplicação e recuperação de jobs.
- Captura sintética ponta a ponta gera MP4 H.264/AAC validado enquanto a captura continua; uso real ainda requer calibração do HUD e homologação humana.

## UI.02 — em revisão

- Dashboard e Monitoramento baseados nas páginas 01, 02, 08 e 09 de Desing/VolleyCuts.pen; recursos locais e comparação visual documentados em docs/UI.md.
- Estados, contagens e diagnósticos usam APIs existentes; sem dados demonstrativos, funções novas do motor ou dependências adicionais.
- Investigação de reprocessamento após cancelamento registrada; correção do motor permanece fora deste escopo.

## UI.01 — em revisão

- Estrutura visual local, navegação e cabeçalho com estados dos serviços existentes. Recursos PEN originais preservados; validação visual contra o PEN pendente.

## 0.6.0 — em revisão

- H01.1: recuperação da autenticação Twitch sem escopos quando `/oauth2/validate` retorna `scopes: null`, sem nova autorização ou ampliação de permissões.
- Categorias fixas e sanitizadas nos logs de autenticação; regressão para formato, identidade, expiração, recuperação e permissões obrigatórias.
- Motor visual opcional, extração por PTS reais, OCR Tesseract local e regiões normalizadas.
- Perfis separados para Just Volleyball não calibrado e placar sintético.
- Confirmação temporal de SCORE_CHANGED e VISUAL_MARKER, sem cortes automáticos.
- Migração SQLite 8 para perfis, eventos com retenção limitada e watermark.
- API local e ferramenta provisória de prévia/calibração; homologação sintética integrada com placar, retenção, corte manual e retomada em nova época.

## 0.5.0 — em revisão

- Missão 05.3: extração MP4 por últimos segundos ou pré/pós-evento, fila persistente limitada, cancelamento e biblioteca unificada.
- Migração SQLite 7: metadados dos cortes locais e recuperação de publicação interrompida.
- Missão 05.3 — correção crítica antes da exportação: recuperação de reservas não destrutiva no Windows, com identidade do processo e preservação de estado indeterminado.
- Missão 05.2: buffer circular com retenção por bytes/duração, reservas internas, recuperação por raiz persistida e leitura incremental de segmentos.
- Migração SQLite 5: associação segura do segmento ao diretório, estado temporal e leases de leitura; registros legados sem raiz ficam preservados.
- Migração SQLite 6: ID da instância proprietária e identidade de criação do processo para detectar PID reutilizado sem encerrá-lo.
- Validação assíncrona limitada, watchdog por avanço real de PTS e processos auxiliares sob o mesmo Job Object.
- Métricas do buffer na API local e interface provisória; teste de endurance de 10 minutos com fonte sintética.

## 0.4.0 — em revisão

- Missão 04.1: expiração de solicitações não enviadas, capacidade separada para download manual e novas tentativas por ID oficial.

- Criação oficial de clipes sob consentimento, fila persistente, download protegido e biblioteca local provisória.
- OAuth incremental para a conta proprietária; integração real ainda não homologada.

## 0.3.0 — em revisão

- Missão 03.1: ativações idempotentes para lives já conhecidas e contingência Helix durante falhas do EventSub.

- Monitoramento de um canal via Helix e EventSub WebSocket, com reconciliação e histórico SQLite.
- Configuração e controle locais; integração Twitch real ainda não homologada.

## 0.2.0 — em revisão

- Missão 02.1: tratamento HTTP distinto, refresh reativo com marcador persistente de incerteza e recuperação de validação com backoff.
- GET interno autenticado centraliza a renovação, sem expor tokens pela API local.

- Autenticação Twitch PKCE para clientes públicos, sessão protegida por DPAPI e interface provisória.
- Homologação com conta real ainda pendente.

## 0.1.0 — em revisão

- Missão 01.1: mensagens de log limitadas a eventos revisados e tratamento sanitizado de exceções HTTP e de inicialização.

- Fundação modular, API local de saúde e versão, configuração validada, logging e SQLite.
- Testes e CI Windows; funcionalidades de missões futuras não implementadas.

## Não lançado — Missão 08.1 (experimental)

- Pontuação determinística e explicável de SCORE_CHANGED, com agrupamento/deduplicação e seleção limitada.
- Executor offline opt-in para VOD autorizada, MP4s H.264/AAC validados e biblioteca HTML/CSV/JSON isolada.
- Testes de score, contexto, janelas e mídia sintética; qualidade real continua aguardando revisão humana.
