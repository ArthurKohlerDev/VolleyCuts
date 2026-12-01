# VolleyCuts

Open-source automated live stream clipping and video editing tool.

**Status: Missões 01 e 02 em revisão; homologação humana e integração pendentes.**

VolleyCuts é um robô local para acompanhar lives da Twitch, detectar momentos relevantes durante a transmissão e preparar vídeos curtos para TikTok, Instagram Reels e YouTube Shorts. O primeiro jogo suportado será Just Volleyball; novos jogos poderão ser adicionados por módulos.

## Objetivos

- Monitorar automaticamente um canal Twitch configurável ou iniciar manualmente por URL.
- Analisar vídeo, áudio e, opcionalmente, chat em tempo real.
- Criar cortes com a API oficial da Twitch quando autorizado e manter um buffer local para precisão e contingência.
- Editar, legendar, classificar e exportar vídeos para revisão humana.
- Operar no Windows, sem serviços pagos obrigatórios e sem exigir placa de captura.

## Fluxo previsto

```mermaid
flowchart LR
 A[Twitch] --> B[Captura e análise]
 B --> C[Motor de decisão]
 C --> D[Clip Twitch ou buffer local]
 D --> E[Edição e legendas]
 E --> F[Biblioteca e aprovação]
 F --> G[Exportação manual]
```

## Documentação

| Documento | Conteúdo |
|---|---|
| [Requisitos](docs/REQUIREMENTS.md) | Escopo e critérios de qualidade |
| [Arquitetura](docs/ARCHITECTURE.md) | Componentes, dados e execução |
| [Twitch](docs/TWITCH.md) | Autenticação, canais, eventos e clipes |
| [Detecção](docs/DETECTION.md) | Estratégia de inteligência e avaliação |
| [Roadmap](docs/ROADMAP.md) | Versões e marcos |
| [Missões](docs/MISSIONS.md) | Entregas e critérios de aceite |
| [Decisões](docs/DECISIONS.md) | Decisões confirmadas e propostas |
| [AGENTS.md](AGENTS.md) | Regras para agentes de desenvolvimento |
| [Contribuição](CONTRIBUTING.md) | Fluxo de contribuição |
| [Segurança](SECURITY.md) | Proteção de dados e reporte |

## Instalação e execução no Windows

Instale Python 3.12 x64 com o Python Launcher (`py`). No PowerShell, na raiz do repositório:

```powershell
.\scripts\setup.ps1
.\scripts\start.ps1
```

Caso a política local bloqueie scripts, use `powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1` e o mesmo formato para os demais scripts. O servidor escuta somente `127.0.0.1:8000`. Para testes e análise:

```powershell
.\scripts\test.ps1
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .
```

Homologação manual: inicie o servidor e, em outro PowerShell, execute:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
Invoke-RestMethod http://127.0.0.1:8000/api/v1/version
Test-Path .\data\volleycuts.sqlite3
```

Os resultados esperados são `status: ok`, `version: 0.2.0` e `True`. Interrompa com Ctrl+C e reinicie para conferir a inicialização repetida. As variáveis em `.env.example` podem ser definidas no ambiente PowerShell; o arquivo não é carregado automaticamente. Diretórios relativos são resolvidos a partir do diretório de execução. O comando `python -m volleycuts` também inicia a aplicação no ambiente virtual. Não coloque credenciais nas configurações ou logs. O log da aplicação só grava mensagens operacionais fixas revisadas; textos livres, argumentos, detalhes de exceções e nomes de módulo desconhecidos são omitidos. Nunca inclua credenciais nas mensagens de origem; novos eventos exigem revisão da lista de mensagens permitidas.

`requirements-lock.txt` fixa dependências diretas e transitivas para Python 3.12 no Windows; atualizações exigem revisão e nova validação. A instalação requer acesso ao índice de pacotes. O SQLite é criado no primeiro início; `PRAGMA user_version` fica reservado para migrações futuras. Nenhuma tabela de funcionalidades futuras é criada.

## Autenticação Twitch (0.2.0, em revisão)

A homologação real deve ocorrer apenas no computador pessoal do mantenedor. Antes, instale e inicie o aplicativo pelos comandos acima. A aplicação inicia sem Client ID. O fluxo solicita um token de usuário sem escopos adicionais, suficiente para consultar os dados básicos da própria conta; não solicita e-mail, chat ou permissões de clipes.

1. Na [documentação de registro da Twitch](https://dev.twitch.tv/docs/authentication/register-app/), abra o Developer Console, entre na sua conta pessoal, confirme e-mail e ative autenticação de dois fatores.
2. Em **Applications**, escolha **Register Your Application**, dê um nome único e selecione a categoria adequada. Configure **OAuth Redirect URL** exatamente como `http://localhost:8000/api/v1/twitch/auth/callback` e selecione o tipo **Public**. O exemplo oficial de [PKCE](https://dev.twitch.tv/docs/authentication/getting-tokens-oauth/) usa localhost e cliente público. Não crie nem forneça Client Secret ao VolleyCuts.
3. Copie apenas o **Client ID** público. Acesse `http://127.0.0.1:8000/`, informe o Client ID e selecione **Conectar com a Twitch**. Conclua ou negue a autorização na Twitch. A resposta local redireciona à página limpa; confirme o nome, login e foto apresentados.
4. Encerre e inicie novamente a aplicação para verificar a recuperação da sessão. Selecione **Desconectar** e confirme que o estado mudou. Se a revogação remota falhar, a página informará que apenas a remoção local foi confirmada; confira as conexões da Twitch.

Se `VOLLEYCUTS_PORT` for alterada, registre a mesma URI acima com a nova porta. O servidor continua vinculado exclusivamente a `127.0.0.1`; somente o callback aceita o Host `localhost`. Se a Twitch recusar o callback ou o escopo vazio, registre o resultado da homologação: o fluxo real ainda não foi testado. O código temporário de autorização pode aparecer no histórico do navegador ou em componentes externos ao aplicativo, apesar do redirecionamento limpo e das políticas `no-store` e `no-referrer`.

As credenciais são criptografadas pelo Windows DPAPI para o usuário atual antes de serem gravadas em `data/twitch-credentials.dpapi` (ou no diretório de dados configurado). Elas não são portáveis para outro usuário Windows. O arquivo de bloqueio impede que duas instâncias compartilhem o mesmo diretório de credenciais. Validação ocorre na inicialização e a cada 55 minutos; falhas temporárias são retomadas automaticamente com backoff e respeito aos limites informados pela Twitch. Um 401 pode provocar uma renovação, mesmo antes da expiração prevista. Quando o resultado de uma renovação é incerto, é necessária nova autorização. Não compartilhe o diretório de dados, capturas de tela de credenciais ou histórico de navegador. O aplicativo não registra detalhes de erros que possam conter segredos.

Os endpoints são `GET /api/v1/twitch/auth/status`, `POST /api/v1/twitch/auth/connect`, `GET /api/v1/twitch/auth/callback`, `POST /api/v1/twitch/auth/disconnect` e `GET /api/v1/twitch/account`. As operações de escrita exigem origem local e JSON; respostas nunca incluem tokens. A configuração e o fluxo foram testados com respostas simuladas, não com uma conta Twitch real.

## Licença

[MIT](LICENSE). VolleyCuts é independente e não é afiliado à Twitch ou aos desenvolvedores dos jogos. Dependências, modelos e mídias possuem licenças próprias.
