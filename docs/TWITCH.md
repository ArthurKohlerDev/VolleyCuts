# Integração Twitch — especificação proposta

Referências oficiais consultadas em 2026-12-01:
- [Clips API](https://dev.twitch.tv/docs/api/reference/clips)
- [Autenticação](https://dev.twitch.tv/docs/authentication/getting-tokens-oauth)
- [Escopos](https://dev.twitch.tv/docs/authentication/scopes)
- [EventSub WebSocket](https://dev.twitch.tv/docs/eventsub/handling-websocket-events)
- [Chat EventSub](https://dev.twitch.tv/docs/chat/authenticating)
- [API Reference](https://dev.twitch.tv/docs/api/reference)

## Canal monitorado
Na configuração inicial, informar login ou URL Twitch, validar host e formato, resolver via Get Users e persistir broadcaster_id e login exibido. A identidade autorizada pode ser diferente do canal; acesso à transmissão não concede autorização para gerenciar clipes. MVP: criador ou editor autorizado; apenas um canal ativo. Modo automático aguarda canal online; modo manual permite iniciar/parar usando configuração ou URL. Não vincular código a um canal específico.

## OAuth
Proposta: aplicativo público Twitch com Device Code Grant ou PKCE, sem segredo embutido. Validar fluxo e registro antes da implementação. Guardar tokens via proteção de credenciais do Windows, validar/renovar conforme documentação, serializar refresh e persistir rotação; revogação ou falta de escopo exige reautorização. Solicitar permissões por função, não todas de uma vez. Cliente distribuído deve ter estratégia documentada de registro/client ID; nunca distribuir segredo.

## Status e chat
Get Streams para bootstrap e reconciliação (inclusive quando app inicia com live ativa). EventSub WebSocket stream.online/offline para mudanças, deduplicação por message ID, keepalive, reconnect e ressubscrição conforme protocolo. Chat opcional via channel.chat.message e autorização adequada (user:read:chat em fluxo de usuário; validar condições). Persistir somente métricas agregadas por padrão. Chat indisponível não bloqueia detecção.

## Clipes
| Operação | Endpoint | Autorização de usuário |
|---|---|---|
| Criação ao vivo | POST /helix/clips | clips:edit |
| Consulta | GET /helix/clips | token válido conforme docs |
| Corte por VOD | POST /helix/videos/clips | channel:manage:clips ou editor:manage:clips |
| Download | GET /helix/clips/downloads | channel:manage:clips ou editor:manage:clips |

Na criação ao vivo a Twitch seleciona uma janela próxima ao pedido; duração configurável de 5 a 60 s não significa controle exato do início. A criação é assíncrona: consultar ID até limite documentado (60 s para Create Clip) e tratar ausência como falha. Para VOD, indicar vod_id, broadcaster_id, editor_id, título, duração e vod_offset final; só usar se o VOD estiver disponível e o mapeamento temporal confiável. O download exige autorização de criador/editor e fornece URL temporária; não persistir como link permanente. Validar identidade e parâmetros antes do pedido.

Criação oficial pode publicar na Twitch; exige opt-in independente da aprovação de exportações. Com opção desligada, VOD indisponível, perda de autorização ou timing impreciso, utilizar corte local quando mídia autorizada estiver disponível. Não assumir que VOD está habilitado ou sincronizado com a live.

## Resiliência
Respeitar cabeçalhos de rate limit, 429, backoff com jitter; 401 renovar quando cabível, 403 explicar permissão/restrição, 404 tratar recurso ausente. Não repetir POST de resultado incerto sem reconciliação. Redigir tokens e URLs temporárias. Testes com mocks antes de teste real consentido; não publicar clip de teste sem autorização. Streamlink recebe mídia separadamente da Helix; respeitar termos e restrições de acesso.

## Implementação em revisão — Missão 02

A versão 0.2.0 implementa cliente público com PKCE S256, sem client secret e sem escopos adicionais para os dados básicos de [Get Users](https://dev.twitch.tv/docs/api/reference/users#get-users). A autorização inclui `scope` vazio; sua aceitação real foi observada na H01, e a recuperação da sessão foi validada na H01.1 em 0.6.0. O callback registrado é `http://localhost:8000/api/v1/twitch/auth/callback` por padrão, conforme o uso de localhost nos [exemplos oficiais de PKCE](https://dev.twitch.tv/docs/authentication/getting-tokens-oauth/). O servidor continua escutando apenas em `127.0.0.1`. Consulte o README para registro e teste manual.

A sessão é validada ao iniciar e a cada 55 minutos, conforme o requisito de [validação horária](https://dev.twitch.tv/docs/authentication/validate-tokens/). Tokens e metadados ficam em arquivo protegido pelo DPAPI do usuário Windows; um bloqueio por diretório impede múltiplas instâncias de renovar o mesmo token simultaneamente. Após um 401 de token de usuário, a aplicação tenta uma única renovação, independentemente da expiração estimada, grava o novo par e valida novamente. Um marcador protegido é salvo antes do refresh: resultado incerto ou interrupção exige nova autorização e não repete o token anterior. Um 401 no refresh ou o exemplo explícito de refresh inválido da Twitch exige nova autorização; outros 400 são tratados como requisição inválida sem presumir sua causa. Erros 403 e 429 não apagam credenciais. Falhas transitórias de validação mantêm os dados protegidos e são repetidas com backoff entre 30 e 300 segundos; no 429, o prazo informado por `Ratelimit-Reset` ou `Retry-After` é respeitado mesmo quando maior. Para integração interna futura, `AuthSession.get_authenticated` oferece apenas GET para caminhos Helix, com no máximo uma renovação e uma repetição; não retorna os tokens. A desconexão remove a cópia local e tenta [revogar](https://dev.twitch.tv/docs/authentication/revoke-tokens/) o token.

O callback responde com redirecionamento para URL limpa, `no-store` e `no-referrer`; não inclui recursos externos. Navegadores ou componentes externos ainda podem registrar o URL temporário com o código de autorização. A validação real permanece limitada à autenticação descrita em [HOMOLOGATION.md](HOMOLOGATION.md).

### H01.1 — resposta sem escopos e diagnóstico

Na autorização real sem permissões adicionais, `/oauth2/validate` retornou HTTP 200 com `scopes: null`. Somente esse null explícito é normalizado para `[]`; ausência do campo, valores que não são listas e itens que não são strings continuam inválidos. A mesma interpretação é usada na validação normal e na verificação do upgrade de clipes: uma lista vazia não satisfaz `clips:edit` e `channel:manage:clips`. As verificações de Client ID, usuário, validade, expiração e identidade retornada pelo Helix permanecem em vigor.

Os diagnósticos usam exclusivamente mensagens fixas aprovadas pelo formatador de logs:

| Mensagem | Categoria |
|---|---|
| `Twitch authentication response format invalid` | JSON, campos ou tipos incompatíveis |
| `Twitch authentication communication failure` | Timeout, conexão, transporte ou servidor 5xx |
| `Twitch authentication identity mismatch` | Identidade ou Client ID divergente |
| `Twitch authentication request rejected` | Rejeição HTTP, autorização, limites ou status inesperado |
| `Twitch authentication unexpected failure` | Categoria interna não reconhecida |

Nenhuma categoria registra texto livre, tokens, código, verificador PKCE, cabeçalhos ou corpo do provedor. O estado público existente e seu backoff são preservados; a distinção detalhada está no log sanitizado. Não é necessário trocar o fluxo por Device Code nem solicitar novos escopos para corrigir essa resposta.

## Implementação em revisão — Missão 03

Canal resolvido por Get Users; consultas de Get Streams usam o broadcaster ID. As assinaturas WebSocket `stream.online` e `stream.offline` utilizam token de usuário sem escopos adicionais. Na conexão inicial, são criadas após o welcome; em desconexão inesperada, um novo socket recria as assinaturas. Na reconexão solicitada pelo servidor, o socket anterior permanece aberto até o welcome do novo e as assinaturas transferidas não são recriadas. O URL recebido é validado contra o host Twitch e usado sem modificações. Referências: [EventSub WebSocket](https://dev.twitch.tv/docs/eventsub/handling-websocket-events/) e [assinaturas](https://dev.twitch.tv/docs/api/reference/eventsub).

Notificações deduplicadas apenas solicitam reconciliação pelo Helix. Duas observações offline bem-sucedidas, separadas por pelo menos dois segundos, confirmam término de sessão conhecida; uma live diferente encerra a sessão anterior por observação, sem alegar horário real de término. Mensagens antigas não devem encerrar uma live mais recente. Falhas de API preservam histórico e indicam estado desconhecido. Após reconexões, o serviço reconcilia novamente. Consultas normais e degradadas usam 60 e 30 segundos, respectivamente; a autenticação central respeita rate limits. Resultados incertos ou conflitos de assinatura são reconciliados pela lista da sessão e não repetidos cegamente. Revogações e recusas bloqueiam novas tentativas EventSub, enquanto o Helix continua em modo degradado se a autenticação permanecer válida. O usuário pode solicitar nova tentativa pelo botão Iniciar; se a autenticação for efetivamente inválida, o monitoramento é interrompido até reconectar a conta.

A integração real permanece pendente de homologação no computador pessoal; testes executados aqui usam transportes simulados e não acessam streams reais.


## Clipes oficiais — contrato atual

A [referência de Create Clip](https://dev.twitch.tv/docs/api/reference/#create-clip) lista `title` e `duration` como parâmetros da requisição, embora seu texto descritivo ainda sugira definir o título pela URL de edição. Esta implementação segue a tabela de parâmetros atual e descarta a URL de edição sensível. Get Clips é consultado por até 60 segundos. O endpoint oficial Get Clips Download usa a identidade do proprietário e `channel:manage:clips`; `editor:manage:clips` não é usado nesta missão. A disponibilidade real dos parâmetros e hosts precisa de homologação pessoal. Criação a partir de VOD fica para trabalho futuro.
