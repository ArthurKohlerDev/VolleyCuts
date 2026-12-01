# VolleyCuts

Open-source automated live stream clipping and video editing tool.

**Status: planejamento técnico — implementação ainda não iniciada.**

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

## Instalação

Ainda não existe uma versão executável. Instruções de instalação serão disponibilizadas nas respectivas missões. Não há promessa de suporte a jogos ou precisão de detecção antes da homologação.

## Licença

[MIT](LICENSE). VolleyCuts é independente e não é afiliado à Twitch ou aos desenvolvedores dos jogos. Dependências, modelos e mídias possuem licenças próprias.
