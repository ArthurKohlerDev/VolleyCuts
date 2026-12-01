# VolleyCuts

Open-source automated live stream clipping and video editing tool.

**Status: Missão 01 implementada, pendente de revisão e homologação humana.**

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

Os resultados esperados são `status: ok`, `version: 0.1.0` e `True`. Interrompa com Ctrl+C e reinicie para conferir a inicialização repetida. As variáveis em `.env.example` podem ser definidas no ambiente PowerShell; o arquivo não é carregado automaticamente. Diretórios relativos são resolvidos a partir do diretório de execução. O comando `python -m volleycuts` também inicia a aplicação no ambiente virtual. Não coloque credenciais nas configurações ou logs. O log da aplicação só grava mensagens operacionais fixas revisadas; textos livres, argumentos, detalhes de exceções e nomes de módulo desconhecidos são omitidos. Nunca inclua credenciais nas mensagens de origem; novos eventos exigem revisão da lista de mensagens permitidas.

`requirements-lock.txt` fixa dependências diretas e transitivas para Python 3.12 no Windows; atualizações exigem revisão e nova validação. A instalação requer acesso ao índice de pacotes. O SQLite é criado no primeiro início; `PRAGMA user_version` fica reservado para migrações futuras. Nenhuma tabela de funcionalidades futuras é criada.

## Licença

[MIT](LICENSE). VolleyCuts é independente e não é afiliado à Twitch ou aos desenvolvedores dos jogos. Dependências, modelos e mídias possuem licenças próprias.
