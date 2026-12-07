# Homologação 06.H — versão 0.6.0

Branch: `mission/06-visual-detection`. PR: [#6](https://github.com/ArthurKohlerDev/VolleyCuts/pull/6). Este documento contém somente evidências sanitizadas; bancos, logs locais e credenciais não integram o repositório.

## H01/H01.1 — autenticação Twitch

Em 2026-12-01, no notebook pessoal Windows, o mantenedor cadastrou um cliente público e realizou pessoalmente o login e o consentimento. Foram preservados PKCE S256 e o callback `http://localhost:8000/api/v1/twitch/auth/callback`.

A primeira tentativa emitiu tokens válidos, mas a validação retornou `scopes: null`. O aplicativo exigia uma lista e apresentou o estado `unavailable`. O diagnóstico reproduziu essa rejeição sem alterar a sessão nem repetir o código OAuth. A H01.1 normaliza null explícito para lista vazia, mantém os demais controles e acrescenta diagnósticos fixos sem conteúdo sensível.

### Resultado funcional real

- Encerramento do processo anterior por Ctrl+C e inicialização do aplicativo corrigido na mesma pasta de dados.
- Health `ok`, versão `0.6.0`, API exclusivamente em `127.0.0.1:8000`.
- Estado `connected`, identidade correspondente à conta de homologação autorizada.
- Credenciais DPAPI existentes recuperadas: mesmos tokens e Client ID, sem exclusão, rotação ou nova autorização.
- Lista de escopos vazia, sem permissões adicionais concedidas.
- Monitoramento, captura e visão em `DISABLED`; criação de clipes oficiais desativada.
- Oito respostas da API e os logs examinados não continham os tokens existentes. O diagnóstico local compara os valores em memória e persiste apenas resultados sanitizados.
- A aplicação foi mantida aberta para acompanhamento do mantenedor.

### Regressão e publicação

A suíte cobre callback e recuperação com null, lista vazia e lista válida; tipos inválidos e campos ausentes; Client ID e identidade divergentes; expiração e refresh; recusa de permissões insuficientes; e ausência de segredos nos logs e respostas HTTP. O workflow Windows executa Ruff, formatação, pip check, JavaScript e a regressão completa com OCR e captura sintética de dez minutos. Os resultados finais do commit estão registrados no PR #6.

Validação local H01.1: **312 testes aprovados, zero falhas e zero ignorados**, incluindo 39 casos novos, em 771,72 segundos. Ruff aprovou o código e a formatação de 91 arquivos; pip check não encontrou dependências quebradas; cinco blocos JavaScript foram aprovados. Houve um aviso de depreciação Starlette/AnyIO. A captura prolongada e o OCR integrado utilizaram exclusivamente mídia sintética e foram aprovados.

### Limites

A recuperação funcional da autenticação foi validada localmente. Refresh real, revogação/logout real, EventSub, monitoramento, captura de live, clipes oficiais e reconhecimento do jogo não foram homologados nesta etapa. H02 e Missão 07 não foram iniciadas. A validação sintética de visão continua distinta da homologação real de Just Volleyball. Revisão humana e integração dos PRs permanecem pendentes; não houve merge ou force push.
