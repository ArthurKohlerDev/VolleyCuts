# Changelog

## 0.5.0 — em desenvolvimento

- Missão 05.2: buffer circular com retenção por bytes/duração, reservas internas, recuperação por raiz persistida e leitura incremental de segmentos.
- Migração SQLite 5: associação segura do segmento ao diretório, estado temporal e leases de leitura; registros legados sem raiz ficam preservados.
- Validação assíncrona limitada, watchdog por avanço real de PTS e processos auxiliares sob o mesmo Job Object.
- Métricas do buffer na API local e interface provisória; teste de endurance de 10 minutos com fonte sintética.

## 0.4.0 — em revisão

- Missão 04.1: expiração de solicitações não enviadas, capacidade separada para download manual e novas tentativas por ID oficial.

- Criação oficial de clipes sob consentimento, fila persistente, download protegido e biblioteca local provisória.
- OAuth incremental para a conta proprietária; integração real ainda não homologada.

## 0.3.0 — em revisão

- Missão 03.1: ativações idempotentes para lives já conhecidas e contingência Helix durante falhas do EventSub.

- Monitoramento de um canal via Helix e EventSub WebSocket, com reconciliação e histórico SQLite.
- Configuração e controle locais; integração Twitch real ainda não homologada.

## 0.2.0 — em revisão

- Missão 02.1: tratamento HTTP distinto, refresh reativo com marcador persistente de incerteza e recuperação de validação com backoff.
- GET interno autenticado centraliza a renovação, sem expor tokens pela API local.

- Autenticação Twitch PKCE para clientes públicos, sessão protegida por DPAPI e interface provisória.
- Homologação com conta real ainda pendente.

## 0.1.0 — em revisão

- Missão 01.1: mensagens de log limitadas a eventos revisados e tratamento sanitizado de exceções HTTP e de inicialização.

- Fundação modular, API local de saúde e versão, configuração validada, logging e SQLite.
- Testes e CI Windows; funcionalidades de missões futuras não implementadas.
