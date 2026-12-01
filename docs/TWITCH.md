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
