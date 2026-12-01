# Instruções para agentes — VolleyCuts

## Escopo e precedência
- Ler este arquivo e docs/REQUIREMENTS.md, ARCHITECTURE.md, DECISIONS.md e MISSIONS.md antes de trabalhar.
- Executar apenas a missão expressamente autorizada. A documentação inicial não autoriza implementar a Missão 01.
- Não antecipar funcionalidades, mudar arquitetura ou adicionar dependências sem justificar e registrar a decisão; solicitar aprovação para mudanças materiais de escopo.
- Preservar trabalho existente; não reescrever histórico, forçar push ou apagar dados.

## Fluxo de desenvolvimento
1. Conferir branch, estado do Git, dependências e missão.
2. Criar branch mission/NN-descricao a partir de main atualizada.
3. Implementar incrementos pequenos, tipados, testáveis, com interfaces desacopladas e erros explícitos.
4. Executar testes pertinentes e regressão; registrar comandos, contagens, falhas e limitações reais.
5. Atualizar documentação, versão e changelog quando aplicável; commit com mensagem descritiva.
6. Abrir PR com escopo, arquivos, evidências e roteiro de homologação. Aguardar aprovação humana antes do merge; somente após homologação e integração confirmada marcar missão concluída.
7. Correções seguem numeração NN.1, NN.2 etc. Não iniciar a próxima missão automaticamente.

## Restrições
- Sem tokens, senhas, gravações privadas, bancos locais ou dados pessoais no Git, logs ou fixtures.
- Não acessar Twitch real, criar clipes públicos, publicar redes sociais ou testar com credenciais reais sem autorização específica. Usar mocks e mídia sintética/licenciada por padrão.
- Não contornar restrições de plataforma, DRM, anúncios, permissões ou limites.
- Não usar comandos shell montados com entrada não confiável; subprocessos com argumentos explícitos, timeouts e encerramento controlado.
- Priorizar captura sobre edição; filas e disco limitados. Painel exclusivamente loopback por padrão.
- Não declarar testes que não executou nem funcionalidades não implementadas.

## Relatório obrigatório
Missão e versão; resumo; mudanças; testes (comandos/resultados); evidências; passos manuais; bloqueios; commit/PR; situação (pendente, em revisão, homologada, integrada). Metas de detecção exigem avaliação em amostra anotada.
