# Segurança

## Versões suportadas
Não há versão executável lançada. Esta política define requisitos para o desenvolvimento; suporte de releases será definido antes da v1.0.

## Reportar vulnerabilidade
Use o recurso de reporte privado de vulnerabilidade do GitHub, se habilitado, ou solicite ao mantenedor um canal privado sem divulgar detalhes exploráveis em issue pública. Informe versão/commit, ambiente, impacto, reprodução segura e evidências redigidas. Não envie tokens ou dados de terceiros. Não há SLA formal nesta fase.

## Controles planejados
- OAuth público sem segredo embutido; armazenamento de tokens protegido pelo Windows; escopos mínimos, renovação e revogação.
- Painel limitado a loopback, validação de origem e CSRF; nenhuma exposição remota padrão.
- Sanitização de caminhos, mídia e entrada; subprocessos sem shell arbitrário; limites de tempo e recursos.
- Credenciais, logs sensíveis, cache, SQLite e gravações fora do controle de versão; fixtures anonimizadas/licenciadas.
- Publicação Twitch apenas com opt-in, publicação externa manual. Respeitar permissões, termos e limites.
- Inventário de dependências, revisão de licenças e atualização de vulnerabilidades. Não declarar controles implementados até que sejam testados.
