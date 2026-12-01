# Registro de decisões

Baseline de planejamento, 2026-12-01. Confirmado significa acordado no planejamento; proposta significa sujeita a aprovação ou validação técnica.

| ID | Status | Decisão |
|---|---|---|
| D01 | Confirmado | VolleyCuts open source, repositório público, desenvolvimento por missões com Codex. |
| D02 | Confirmado | Acompanhar a transmissão ao vivo, não depender de baixar VOD completo. |
| D03 | Confirmado | API oficial Twitch como base da integração; captura independente para análise e contingência. |
| D04 | Confirmado | Canal configurável por login/URL; modo automático do início ao fim e modo manual; inicialmente uma live simultânea. |
| D05 | Confirmado | Primeiro jogo Just Volleyball, extensível a outros; processamento local em notebook separado; publicação externa manual. |
| D06 | Proposta | Python/FastAPI/SQLite, painel web loopback, Streamlink/FFmpeg, OpenCV/OCR e transcrição local. |
| D07 | Proposta | Buffer 180 s, alvo 30 s, score 60, cooldown 15 s, parâmetros ajustáveis. |
| D08 | Proposta | OAuth público Device Code ou PKCE, armazenamento seguro no Windows. |
| D09 | Proposta | Início com Windows opcional; publicação de clipes Twitch desativada por padrão e sujeita a opt-in. |
| D10 | Proposta | Seis telas e exportação vertical/horizontal, branding personalizável, MIT para código. |
| D11 | Proposta | Metas quantitativas e roadmap de 16 missões. |

## Pontos pendentes
- Obter gravações autorizadas para reconhecer HUD e eventos; decidir quais exigem modelo.
- Aprovar visual do painel e presets verticais, retenção e orçamento de disco.
- Homologar OAuth, comportamento de publicação Twitch, sincronização VOD e recepção de stream.
- Medir desempenho no hardware alvo; decidir versões, dependências e estratégia de instalador.
- Não confundir arquitetura proposta com funcionalidades implementadas.

Novas decisões devem incluir contexto, alternativas, decisão, consequências e data. Mudança material exige aprovação do mantenedor.

## D12 — Fundação da Missão 01 (2026-12-01)

Contexto: executar API e testes localmente no Windows sem antecipar o pipeline de mídia. Alternativas: Python mais recente ou versões antigas. Decisão: Python 3.12, FastAPI 0.115.12, Uvicorn 0.34.2, SQLite da biblioteca padrão, Pytest 8.3.5 e Ruff 0.11.10, com transitivas fixadas em requirements-lock.txt. Python 3.12 é estável e dispõe de distribuição Windows e amplo suporte das bibliotecas escolhidas. Compatibilidade das dependências futuras precisa ser confirmada quando selecionadas; elas não foram instaladas nesta missão. O custo do lock é revisar e atualizar versões e licenças deliberadamente. Configuração vem de variáveis de ambiente; servidor limitado a 127.0.0.1. Logs de aplicação são JSON rotativos e mensagens de erro são genéricas para evitar vazamentos.

## D13 — Autenticação Twitch da Missão 02 (2026-12-01)

Contexto: cliente Windows público sem segredo distribuído. Alternativas: Device Code ou backend confidencial. Decisão: Authorization Code com PKCE S256, sem client secret; Client ID informado localmente, usuário autenticado independente do canal. Solicita escopo vazio, pois Get Users não exige escopos para os dados básicos; a aceitação do parâmetro vazio ainda requer homologação real. O endpoint de callback usa a mesma porta da API.

Tokens e estado necessário à sessão são criptografados pelo DPAPI do usuário Windows; o arquivo recebe somente ciphertext. O diretório admite uma instância autenticadora por vez, evitando refresh simultâneo entre processos. Validação no início e a cada 55 minutos; refresh somente após invalidação de token vencido. Uma renovação de resultado incerto requer nova autorização, evitando reuso cego. httpx, antes apenas de testes, passa a dependência de execução na versão já fixada 0.28.1. Logs de httpx/httpcore são desativados para proteger cabeçalhos e corpos. Homologação real e verificação da URL de callback no console Twitch continuam pendentes.
