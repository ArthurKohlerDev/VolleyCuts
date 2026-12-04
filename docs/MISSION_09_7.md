# Missão 09.7 — análise global de gravações

Versão 0.6.0 experimental. **Em revisão; sem homologação ou integração.**
Branch `mission/09.7-vod-highlights`, base exata `25b8352` da
`mission/09.6-local-clip-storage`. O PR #15 estava aberto em rascunho no início;
os PRs #14 e #13 também estavam abertos em rascunho. Nenhum foi alterado ou integrado.

## Resultado e impedimento do acesso direto

O fluxo completo implementado é **MP4 local autorizado → análise integral amostrada →
classificação highlights-1 → ranking global → MP4s → Biblioteca**, pelo painel.
Não exige partidas manuais. O destino é a preferência local da 09.6.

**Colar um link Twitch ainda não inicia análise de mídia. O critério principal do link
automático permanece pendente.** O botão ANALISAR VOD valida o link, consulta metadados
oficiais da conta conectada e informa a indisponibilidade do acesso direto. A alternativa
de MP4 local prevista na missão está funcional; não se declara um download remoto homologado.

Investigação em 04/12/2026:

- [Get Videos, Twitch](https://dev.twitch.tv/docs/api/videos/): permite consultar ID,
  proprietário, título e duração; os metadados não fornecem, por si, uma origem local
  com acesso temporal validado para renderização.
- [CLI Streamlink 8.6.3](https://streamlink.github.io/cli.html) oferece início por offset
  e duração HLS. Isso não demonstra o alinhamento entre tempo global, keyframe, PTS e
  segmentos recuperados em duas aberturas independentes.
- [Plugin Twitch 8.6.3](https://github.com/streamlink/streamlink/blob/8.6.3/src/streamlink/plugins/twitch.py)
  usa acesso específico do provedor e pode exigir client-integrity via navegador.
  [Worker HLS da versão fixada](https://github.com/streamlink/streamlink/blob/8.6.3/src/streamlink/stream/hls/hls.py)
  contém navegação por segmentos, requisições de playlists e tratamento de chaves.
  O adaptador existente de LIVE não estabelece o contrato de VOD necessário.

O impedimento desta entrega é a ausência de um adaptador comprovado que simultaneamente
restrinja todas as requisições/redirecionamentos, rejeite conteúdo protegido, preserve
tempos/descontinuidades e recupere as janelas selecionadas sem uma cópia integral.
Não se conclui que Streamlink seja incapaz disso. Esse adaptador não foi implementado
ou validado nesta missão. Nenhuma VOD real, credencial anterior ou gravação privada foi
usada para investigar. A opção conservadora foi manter `direct_access=false` e usar a
alternativa local expressamente autorizada, sem extrair URLs assinadas ou transferir tokens.

## Uso pelo painel

1. Em **Meu bot → Armazenamento**, salvar o destino dos MP4s, conforme 09.6.
2. Em **Reconhecimento visual**, salvar um perfil calibrado com as duas regiões do placar.
3. Parar o bot/LIVE e aguardar os cortes locais pendentes.
4. Abrir **Analisar VOD**. Marcar a autorização para a mídia.
5. Para consultar Twitch, informar `https://www.twitch.tv/videos/ID` e usar ANALISAR VOD.
   Somente o canal da conta conectada é aceito nessa consulta. Excluída/expirada/sem
   permissão não é distinguível com segurança quando Helix não retorna o registro.
6. Na alternativa local, usar **Escolher MP4 no Windows** ou preencher o caminho;
   escolher perfil, quantidade 1–20 (padrão 10) e duração 5–60 s (padrão 30).
7. Clicar **ANALISAR MP4 AUTORIZADO**. Conferir progresso, momentos, aprovados,
   selecionados, MP4s, limitações e erros. CANCELAR ANÁLISE preserva MP4s finalizados.
8. Abrir **Biblioteca**, filtrar **VOD local autorizada**, reproduzir, baixar e revisar.
   A origem local é explícita; nenhum clipe é apresentado como obtido da Twitch.
9. **Comparar candidatos e seleção** mostra horários, notas e motivo da seleção/descarte.
   Repetir a mesma entrada/configuração retorna o job anterior. A opção explícita de
   nova análise cria outro job e novos arquivos, sem sobrescrever os anteriores.

Operação normal pelo painel, sem comandos. A instalação de homologação deve permanecer
separada da instalação real; este trabalho não atualizou a instalação em uso.

## Serviços e contratos

Foram examinados `scoring.offline` e `clips.vod` antes da implementação. O primeiro
depende de um CSV histórico e gera uma biblioteca HTML isolada: não foi usado para
simular OCR ou integração com a Biblioteca. O segundo fornece supervisor de processos,
probe, renderização H.264/AAC, validação estrutural, decodificação completa e publicação
atômica sem sobrescrita. Recebeu limites de stdout/saída e threads explícitos compatíveis
com seus consumidores anteriores.

`vod.service` coordena `OCRProcess`, `VisualDetector`, `ActivityAnalyzer`, `assess` e
`position` de highlights-1. Os serviços LIVE e seu buffer não recebem eventos VOD.
`vod.repository` persiste jobs/candidatos e insere os clipes na tabela existente.
Migração aditiva **14**: duas tabelas, índice de uma tarefa ativa e duas colunas em clips.
Revisões humanas conservam os snapshots de nota/confianças/justificativas existentes.

Fase A lê o arquivo do início ao fim em blocos de 4 s, a 3 amostras/s, até 960×540.
Não descarta blocos por atraso como o modo LIVE. Os tempos são segundos normalizados
do arquivo; FFmpeg faz seek e amostragem temporal. Arquivos sem origem próxima de zero,
sem áudio/vídeo decodificável ou com bloco incompleto são recusados. Uma cauda
terminal menor que 1/3 s pode não produzir amostra; isso não é tratado como corrupção. VFR e HUDs reais
não têm homologação específica. Amostragem não significa reconhecimento de todos os frames.

Só incrementos unitários confirmados por OCR abrem candidatos; resets não são pontos.
Confiança OCR filtra confiabilidade; não aumenta proporcionalmente a relevância.
Atividade visual prolongada é possível rally, sem detector semântico de ataque, defesa
ou bloqueio. Contexto de empate/liderança/sequência é o mesmo da 09.5. A configuração
visual é capturada no início. **Áudio não participa da análise VOD nesta versão**;
o áudio original continua nos MP4s. Ausência de OCR confiável produz zero candidatos.

Fase B começa somente após a leitura completa. Limiar fixo 60, ordem por nota decrescente
e desempate por início/ID. Descarta qualquer sobreposição positiva com uma janela já
selecionada, política conservadora. Seleciona até N; nunca preenche com notas inferiores.
Uma renderização por vez recupera somente a janela local selecionada. O arquivo original
fica aberto para leitura durante as duas fases, sem compartilhamento de escrita/exclusão,
e sua identidade/tamanho/mtime são conferidos por bloco e antes de cada renderização.

## Limites, isolamento e recuperação

- Windows; MP4 local com áudio e vídeo; arquivo até 64 GiB; duração de 1 s a 12 h.
  Trecho pedido maior que a gravação é limitado ao tamanho da mídia.
- Uma tarefa ativa, nenhuma fila de VODs pendentes, até 20 MP4s/job, 10.000 candidatos/job
  e 100 jobs persistidos. Atingir o limite exige manutenção explícita futura; não há
  limpeza automática dos registros históricos nem dos vídeos.
- Até 20 MiB de stdout por bloco, cerca de 18,7 MB de RGB no tamanho máximo;
  OCR e atividade sequenciais, históricos limitados da 09.5, decoder/filtro com um thread
  e encoder com dois. Não são uma garantia de working set total ou utilização no hardware.
- Zero mídia temporária de análise em disco. Uma `.part` de renderização, até 512 MiB,
  limitada também pelo orçamento e reserva livre da 09.6; sem cópia permanente da VOD.
  Timeouts por leitura (30 s), probe (20 s), render (180 s), validação (60 s) e OCR existente.
  Falhas terminam a tarefa; não há loop de rede ou reinício automático da análise.
- Preferência, volume, quota e reserva livre são capturados por job e conferidos antes
  de cada MP4. O destino fica bloqueado na API e na transação de armazenamento enquanto
  há VOD ativa. Ausência/troca de HD não redireciona a saída.
- Mutações de bot/captura/visão/automação/monitor/armazenamento e VOD são serializadas
  por um mutex HTTP. Uma VOD ativa bloqueia os controles LIVE; LIVE habilitado, captura
  ativa, visão/automação ou jobs locais pendentes impedem novo job VOD. API loopback
  mantém Host, Origin, JSON, ausência de cache e erros sanitizados.
- Cancelamento aguarda o encerramento dos helpers; `.part` própria é limpa e MP4 READY
  permanece intacto. Reinício marca jobs ativos como INTERRUPTED; não reabre a gravação
  automaticamente. Uma publicação atômica anterior à gravação de READY é revalidada e
  adotada quando o HD está acessível. Somente o temporário exato de um clipe persistido
  pode ser removido. Recuperação de mídia publicada aguarda reinício ocioso se LIVE já
  estiver usando recursos. Mídia finalizada nunca é apagada.

## Testes automatizados

Fixtures e mídia sintética; nenhum acesso Twitch real. Comandos de desenvolvimento
executados com Python 3.12 e dependências já fixadas da 09.6, via PYTHONPATH deste
worktree; sem instalar pacotes ou reutilizar dados/credenciais reais.

```text
python -B -m pytest -q -p no:cacheprovider --junitxml=.tmp/mission-09.7/regression-full.xml
python -B -m ruff format --check .
python -B -m ruff check --no-cache .
python -B scripts/check_javascript.py
python -B -m pip check
```

FFmpeg e modelo OCR fixados já presentes foram indicados por
`VOLLEYCUTS_TEST_FFMPEG_DIR` / `VOLLEYCUTS_TESSDATA_DIR`. Nenhuma ferramenta foi instalada
globalmente. O opt-in de soak do bot continua sendo o da base.

Cobertura nova: links/SSRF, consentimento, conta própria, VOD ausente, rede e redação,
ranking global de 10 entre 35, sobreposição, limiar, durações, zero OCR, falha do motor,
fila/idempotência/repetição, disco insuficiente simulado, cancelamento, interrupção,
migração/preservação, controles HTTP e ações DOM. Limites de recursos são explícitos;
não houve disco fisicamente cheio, desconexão real de HD ou teste de VOD Twitch restrita.

Primeira regressão unitária: 324 aprovados e uma falha na fixture legada que comparava
`SELECT *` com exatamente três colunas. A migração acrescentou duas colunas nulas;
passou-se a conferir explicitamente os campos anteriores, preservando a verificação.
O reteste focado passou. Uma coleta conjunta revelou colisão de nomes de módulos;
o teste nativo foi renomeado para `test_vod_native.py`. Essas tentativas não contam
como regressão completa aprovada.

A execução longa encontrou ainda duas expectativas legadas de monitoramento fixadas
no esquema 13. Foram atualizadas para 14, mantendo a lista exata de tabelas acrescida
somente de vod_jobs/vod_candidates. Um primeiro reteste sob carga expôs a espera fixa
de 20 ms no handoff EventSub; trocada pela espera do callback (timeout 1 s), mantendo
a afirmação de que o socket anterior só fecha após welcome do novo. **45 testes de
monitoramento passaram em 8,53 s** no reteste final. Não houve mudança no EventSub do produto.

**Regressão concluída em lotes: 515 testes distintos aprovados, 1 soak opcional
pulado, nenhuma falha pendente após retestes.** A execução integral coletou 513
casos: **510 aprovados, 2 falhas nas expectativas de esquema descritas acima,
1 pulado e 1 aviso**, em **1.114,11 s (18 min 34 s)**. As duas falhas passaram no
reteste dos 45 casos de monitoramento; não se apresenta a primeira execução como verde.
A captura circular nativa de dez minutos, os dois casos LIVE com destinos padrão/outra
letra e a automação de cortes passaram nessa execução integral. Lote VOD final: **43 testes aprovados, zero
falhas/ignorados, 31,87 s**, incluindo OCR/FFmpeg reais, cancelamento/repetição e
bloco terminal fracionário. O lote focado com compatibilidade de automação teve
**53 aprovados em 7,47 s**; não somar repetições. Ruff format/check de 137 arquivos,
12 blocos/scripts JavaScript e pip check aprovados. Um aviso Starlette/AnyIO da base.
A coleta longa começou antes de três testes adicionais, que estão cobertos no lote
VOD final; o total distinto acima vem da união dos IDs aprovados nos relatórios JUnit
(regressão integral, monitoramento corrigido e VOD final), sem somar repetições.

## Evidência nativa e comparação

Teste `tests/integration/test_vod_native.py`: FFmpeg gerou uma gravação sintética de
120 s; OCR Tesseract real, atividade e classificação reais percorreram a mídia inteira.
**8 candidatos; 2 aprovados; 2 selecionados; 2 MP4s de 30,000 s**, H.264/AAC, com
probe/estrutura/decode completos, download HTTP 200 e leitura parcial 206. Revisão e
reinício recuperando uma publicação já existente passaram; hashes do arquivo fonte
e dos MP4s foram preservados. Primeiro ensaio: **1 teste aprovado em 43,57 s**,
incluindo preparação. O exercício até o relatório levou 36,34 s; não é medição de CPU.

| Evento na gravação | Nota | Resultado | Janela |
|---:|---:|---|---|
| 6 s | 15 | abaixo de 60 | 0–30 s |
| 18 s | 15 | abaixo de 60 | 0–30 s |
| 32 s | 18 | abaixo de 60 | 7–37 s |
| 50 s | 67 | selecionado | 25–55 s |
| 66 s | 15 | abaixo de 60 | 41–71 s |
| 78 s | 15 | abaixo de 60 | 53–83 s |
| 92 s | 18 | abaixo de 60 | 67–97 s |
| 110 s | 67 | selecionado | 85–115 s |

OCR: 0,88–0,91 para pontos comuns, 0,91 para os dois selecionados; continuidade visual
destes: 0,97959. A separação vem da atividade, não da confiança OCR. Não representa
precisão esportiva validada. O teste determinístico de 35 candidatos demonstra que os
dez últimos, com notas superiores, vencem os primeiros depois do scan completo.

Manifesto sanitizado e comparação: [MISSION_09_7_EVIDENCE.json](MISSION_09_7_EVIDENCE.json).
MP4s locais preservados em `.tmp/mission-09.7/`, ignorados pelo Git:

- `8c1dace1de084dd7847c02a62ddc6134.mp4`: 541.475 bytes;
  SHA-256 `9106207c99ce9a038df9e010544b9463454766b9e7f5fc6a252bc48abc55ffc6`.
- `cb3cd9dc5f504edeac4fda7ebb3c2fea.mp4`: 541.277 bytes;
  SHA-256 `1b99c346bcb5f737d414e5daf0cb53816a5eef04806134d99b1b451fea7c8d16`.

## Conferência da interface

Servidor isolado na porta 8097, banco e mídia de teste próprios, Twitch desconectada e
captura DISABLED. Navegador confirmou campos, perfil/destino, 8/2/2/2, comparação,
erro de domínio inválido e Biblioteca com origem, início, nota/confianças/justificativas.
Reprodução real avançou a 3,906 s, duração 30 s, `readyState=4`, sem erro.
O seletor Win32 foi aberto de verdade, recebeu o caminho de um MP4 sintético e
retornou exatamente esse arquivo após Abrir, com saída JSON e processo encerrado. A conferência encontrou a ausência de vod.js na lista estática:
corrigida e coberta por teste HTTP. A prévia foi encerrada.

## Pendências de homologação

Revisão do PR rascunho; instalação de teste separada; perfil real calibrado; teste de
HD físico; volumes longos/VFR e consumo no hardware alvo; futura origem
Twitch restrita e temporalmente validada com consentimento específico do operador.
Sem merge, deploy, acesso a mídia privada ou mudança nos MP4s/bancos anteriores.

## Publicação

[PR #16 em rascunho](https://github.com/ArthurKohlerDev/VolleyCuts/pull/16), sobre a
09.6. Primeiro incremento: `1b75d1128022e3a3939ba3b3f81e53b2d1b7ee15`. Sem merge.

Resumo de validação sanitizado: [MISSION_09_7_VALIDATION.json](MISSION_09_7_VALIDATION.json).
A CI do commit final é independente desta evidência local; conferir o estado no PR.
