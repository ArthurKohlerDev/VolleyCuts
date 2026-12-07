# Missões e critérios de aceite

## Missão 09.8 — memória de avaliações e aprendizado local

**Em revisão; implementação isolada, sem migração do banco em uso, homologação com clipes
reais ou merge.** PR #17 em rascunho. Memória SQLite aditiva (schema 16), um exemplo por
clipe com histórico de correção, avaliação opcional por nota/categorias/jogada perdida e
modelo adaptativo opcional para VOD com validação leave-one-VOD-out, ativação manual e
retorno ao baseline.
Aprovar/rejeitar continua em um clique; o motor LIVE e a análise VOD ativa não foram
alterados. Testes sintéticos: 385 unitários e 168 de integração aprovados. Limites,
roteiro e evidências: [MISSION_09_8.md](MISSION_09_8.md).

## Complemento 09.7.1 — acesso direto à VOD pública

**Em revisão; PR #16 em rascunho, sem homologação ou integração.** Prova técnica real
de acesso e recuperação temporal aprovada antes da integração. Adaptador em duas fases,
controles de requisição e recursos, renderer/ranking/Biblioteca/armazenamento reutilizados.
Critério técnico de mídia comprovado na VOD autorizada: 21.297,059 s/2.130 segmentos,
526 candidatos → ranking global → dez MP4s de 30 s no HD, sem download manual. OAuth/Helix
reais e avaliação esportiva anotada permanecem sem homologação.
[Relatório e limites](MISSION_09_7_1.md).

## Missão 09.7 — análise global de gravações

**Em revisão; sem homologação ou integração.** Alternativa de MP4 local autorizado
funcional pelo painel, análise completa amostrada, ranking global, MP4/Biblioteca,
cancelamento, limites, persistência e isolamento LIVE. Consulta de metadados Twitch
implementada. A limitação original do acesso direto foi tratada pelo complemento 09.7.1
acima. Histórico da entrega local: [MISSION_09_7.md](MISSION_09_7.md).

## Missão 09.6 — armazenamento dos clipes locais

**Em revisão, sem homologação nem integração.** Escolha de pasta pelo painel/Windows,
preferência independente da Twitch, destino por job, limites e Biblioteca com raízes
históricas. Não grava a live inteira nem move MP4s anteriores. Testes, uso e limitação
de HD físico: [MISSION_09_6.md](MISSION_09_6.md).


## Missão 09.5 — seleção experimental de destaques

**Em revisão, sem homologação nem integração.** Confiança separada de relevância,
atividade visual leve, áudio opcional, contexto de placar, janelas durante a live e
revisão humana persistida. Comparação sintética não comprova qualidade esportiva.
Uso, métricas e protocolo: [MISSION_09_5.md](MISSION_09_5.md).


## Missão 09.4 — bot autônomo

**Experimental, em revisão.** Um controle de ciclo de vida para monitoramento, captura,
OCR e clipes locais, recuperação limitada e volume provisório por tempo durante a live.
Não homologa partidas, qualidade esportiva nem instalação completa. Uso, investigação,
testes e limites: [MISSION_09_4.md](MISSION_09_4.md). Sem merge das bases anteriores.

As Missões 01–06 estão **em revisão**, em PRs encadeados. As Missões 02–06 foram iniciadas por autorização explícita antes dos merges anteriores; homologação humana e integração permanecem pendentes. A Missão 06 possui validação exclusivamente sintética; Just Volleyball não foi homologado. Antes de cada nova missão o mantenedor aprova o prompt específico e os critérios.

A etapa H01/H01.1 acrescenta validação funcional real somente da autenticação Twitch e da recuperação da sessão em 0.6.0, conforme [HOMOLOGATION.md](HOMOLOGATION.md). Isso não homologa reconhecimento visual, monitoramento ou clipes. H02 e Missão 07 permanecem não iniciadas; revisão e integração dos PRs continuam pendentes.

| ID | Escopo | Aceite mínimo |
|---|---|---|
| 01 | Estrutura Python, configuração, logging, testes, CI, documentação | Instalação limpa, smoke test local, suíte executável e CI; nenhum acesso Twitch real. |
| 02 | OAuth e identidade | Login/logout, validação/refresh e falhas simuladas; segredos fora do Git; teste real autorizado. |
| 03 | Canal e supervisor | Login/URL resolvido, live já ativa, início/fim, reconnect e duplicatas em mocks; validação manual. |
| 04 | Adaptador de clips | Criar, consultar, baixar em mocks; tratar 401/403/429 e timeout; opt-in; teste real somente autorizado. |
| 05 | Captura e buffer | Fonte de teste contínua, limite em bytes/tempo, pré/pós-evento, lacunas, limpeza segura, teste live consentido. |
| 06 | Detector visual | OCR/ROI e eventos comprovados em fixtures autorizadas; registrar métricas e falhas, sem alegações sem evidência. |
| 07 | Áudio/chat | Sinais com timestamps, chat opcional, silêncio e desconexão não bloqueiam pipeline. |
| 08 | Score | Pesos configuráveis, confiança, deduplicação e agrupamento; testes determinísticos e avaliação inicial. |
| 09 | Automação | Evento produz corte local reproduzível; clip oficial opcional; recuperação sem duplicar jobs; teste ponta a ponta. 09.1 cobre somente o protótipo local experimental. |
| 10 | Editor | Exportar MP4 9:16 e 16:9 reproduzíveis, áudio sincronizado, gameplay legível, preservar original. |
| 11 | Legendas | Transcrição local, timestamps, correção manual, fallback sem fala/modelo; medir custo no hardware alvo. |
| 12 | Painel | Seis telas, configuração de canal, revisão e ações de biblioteca, estados e erros; loopback protegido. |
| 13 | Personalização | Cores, logo, fontes e presets sem dependência de marca específica; prévia e persistência. |
| 14 | Robustez | Limites, backpressure, reinício, perda de rede, disco cheio e tokens expirados; teste prolongado e métricas. |
| 15 | Distribuição | Instalação Windows limpa e remoção documentada, dependências/licenças, configuração OAuth e preservação de dados. |
| 16 | Homologação | Live consentida de >=4 h, conjunto anotado, metas de requisitos verificadas, relatório e documentação de uso. |

## Missão 01 — preparação
Quando expressamente autorizada: criar scaffold modular em src/volleycuts, pyproject, testes unitários/smoke, configuração local não secreta, logging redigido, CI Windows, README de desenvolvimento e changelog. Selecionar Python e versões suportadas após verificar compatibilidade das dependências futuras; não instalar modelos nem implementar OAuth, captura, IA ou editor. Demonstrar instalação em ambiente limpo, testes e validação de configuração. Reportar ausência de Windows real se testes ocorrerem em outro ambiente.

## Definition of Done
Escopo cumprido; nenhum segredo; testes reais registrados; documentação atualizada; PR revisável; homologação humana e integração em main confirmadas. Bloqueios não contam como aprovação. Correções NN.1 etc. devem preservar critérios originais.

## Missão 09.3 — automação pelo painel

**Em revisão; experimental.** Controles sem PowerShell, partidas delimitadas manualmente,
prioridade entre candidatos disponíveis e até dez envios persistentes por partida.
Não promete os dez melhores momentos de toda a partida. Escopo, uso, persistência,
recuperação e preparação para seleção futura: [MISSION_09_3.md](MISSION_09_3.md).

## Missão C.01 — estabilização temporal

**Em revisão.** Correção de seleção e reserva em fronteiras internas; homologação humana e integração pendentes. Consulte CAPTURE.md para política e limitações.

## Missão H06.4 — referência visual

**Em revisão.** Preservação temporária da referência durante ocultação curta; avaliação anotada e homologação humana pendentes.

## Missão 08.1 — protótipo offline autorizado

Em implementação experimental, aguardando revisão humana. Consome SCORE_CHANGED H06.4,
classifica confiabilidade, agrupa/seleciona até 10 janelas e gera MP4s A/V locais de VOD
própria, em saída isolada. Não homologa reconhecimento nem habilita automação ao vivo.
Arquitetura, política de score, execução e limitações: [MISSION_08_1.md](MISSION_08_1.md).

## Missão 09.1 — automação experimental durante lives

**Em revisão — desenvolvimento experimental.** A automação permanece desativada, exige
ativação explícita e usa captura sintética/OCR/FFmpeg em validação. O detector real de
Just Volleyball ainda precisa de homologação humana; não usar em live real até esse perfil
estar calibrado e a missão receber autorização específica. A implementação, API local,
limites, evidências e procedimento de homologação estão em [MISSION_09_1.md](MISSION_09_1.md).
