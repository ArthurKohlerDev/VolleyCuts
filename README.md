# VolleyCuts

Open-source automated live stream clipping and video editing tool.

**Status desta branch: complemento 09.7.1 experimental em revisão no PR #16, sobre a 09.6. VOD pública autorizada integral → ranking → 10 MP4s comprovado em ambiente isolado. Sem merge ou alteração da instalação em uso.**

## Analisar uma gravação pelo painel

Em **Analisar VOD**, confirme a autorização, escolha um MP4 local, o perfil OCR salvo,
até 20 clipes (padrão 10) e 5–60 s por clipe (padrão 30). **ANALISAR MP4 AUTORIZADO**
percorre toda a mídia antes de ordenar os candidatos, eliminar sobreposições e gerar
os MP4s no destino da 09.6. Progresso, comparação e cancelamento ficam no painel;
reprodução, download e revisão ficam na Biblioteca. Pare o modo LIVE para analisar.

Para uma VOD pública do canal conectado, cole o link, escolha as mesmas preferências e
clique **ANALISAR VOD**. O acesso usa os mecanismos públicos do Streamlink, em processo
isolado, com checagem de identidade/PTS/hashes e recuperação somente das janelas finais.
Vídeos privados/restritos/protegidos são recusados. O ensaio real percorreu 5h55 de mídia,
classificou 526 candidatos e gerou dez MP4s de 30 s. Não há cópia permanente da gravação,
partidas manuais ou clipes fabricados para preencher a quantidade.
[Estado e evidências do acesso direto 09.7.1](docs/MISSION_09_7_1.md).
[Histórico da alternativa MP4 da 09.7](docs/MISSION_09_7.md).

## Escolher o HD dos clipes

Em **Meu bot → Armazenamento**, escolha uma pasta pelo Windows ou digite seu caminho
e clique **Salvar destino**. Depois use **INICIAR BOT** normalmente. Novos MP4s locais
ficam em `pasta-escolhida\originals`; o buffer é separado e os clipes anteriores não
são movidos. Há espaço/limites no painel e erros sem fallback quando o HD falta. Espere
os jobs terminarem para mudar. Essa preferência não altera clipes oficiais da Twitch.
[Uso, persistência e validação 09.6](docs/MISSION_09_6.md).

## Seleção experimental durante a live

O bot diferencia confiança OCR e relevância experimental. Atividade visual prolongada,
áudio opcional e contexto ajudam a priorizar candidatos disponíveis; não reconhecem
jogadas esportivas homologadas. A Biblioteca mostra confiança, motivos e revisão. O fluxo
continua automático e gera MP4s durante a live. [Uso, pesos e evidências 09.5](docs/MISSION_09_5.md).

## Abrir e usar o bot no Windows

Com o ambiente Python e as ferramentas do projeto preparados, dê dois cliques em
**Iniciar VolleyCuts.cmd**. O painel abre em **Meu bot**. Depois da configuração inicial
da conta Twitch, canal e perfil de placar, confirme a captura e clique **INICIAR BOT**.
O bot aguarda a live, inicia recepção/OCR/cortes e salva MP4s locais para revisar na
Biblioteca. Use **PARAR BOT** para encerrar o ciclo. Não é necessário PowerShell para
operar os módulos; configuração inicial e diagnóstico ficam na **Área avançada**.

Enquanto não há delimitação homologada de partidas, o volume é provisório por tempo:
padrão de até 10 envios a cada 30 minutos, com renovação automática durante a live.
Isso não é apresentado como dez melhores jogadas nem como cota por partida detectada.
Dados do launcher ficam em `%LOCALAPPDATA%\VolleyCuts\app`; nada é copiado de outras
instalações. Fluxo, investigação de falhas, recuperação e testes: [Missão 09.4](docs/MISSION_09_4.md).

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
| [Homologação](docs/HOMOLOGATION.md) | Evidências sanitizadas e limites da validação real |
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

Os resultados esperados são `status: ok`, `version: 0.6.0` e `True`. Interrompa com Ctrl+C e reinicie para conferir a inicialização repetida. As variáveis em `.env.example` podem ser definidas no ambiente PowerShell; o arquivo não é carregado automaticamente. Diretórios relativos são resolvidos a partir do diretório de execução. O comando `python -m volleycuts` também inicia a aplicação no ambiente virtual. Não coloque credenciais nas configurações ou logs. O log da aplicação só grava mensagens operacionais fixas revisadas; textos livres, argumentos, detalhes de exceções e nomes de módulo desconhecidos são omitidos. Nunca inclua credenciais nas mensagens de origem; novos eventos exigem revisão da lista de mensagens permitidas.

`requirements-lock.txt` fixa dependências diretas e transitivas para Python 3.12 no Windows; atualizações exigem revisão e nova validação. A instalação requer acesso ao índice de pacotes. O SQLite é criado no primeiro início; `PRAGMA user_version` acompanha as migrações versionadas de monitoramento, clipes e captura (atualmente versão 8).

## Autenticação Twitch (0.2.0, em revisão)

A homologação real deve ocorrer apenas no computador pessoal do mantenedor. Antes, instale e inicie o aplicativo pelos comandos acima. A aplicação inicia sem Client ID. O fluxo solicita um token de usuário sem escopos adicionais, suficiente para consultar os dados básicos da própria conta; não solicita e-mail, chat ou permissões de clipes.

1. Na [documentação de registro da Twitch](https://dev.twitch.tv/docs/authentication/register-app/), abra o Developer Console, entre na sua conta pessoal, confirme e-mail e ative autenticação de dois fatores.
2. Em **Applications**, escolha **Register Your Application**, dê um nome único e selecione a categoria adequada. Configure **OAuth Redirect URL** exatamente como `http://localhost:8000/api/v1/twitch/auth/callback` e selecione o tipo **Public**. O exemplo oficial de [PKCE](https://dev.twitch.tv/docs/authentication/getting-tokens-oauth/) usa localhost e cliente público. Não crie nem forneça Client Secret ao VolleyCuts.
3. Copie apenas o **Client ID** público. Acesse `http://127.0.0.1:8000/`, informe o Client ID e selecione **Conectar com a Twitch**. Conclua ou negue a autorização na Twitch. A resposta local redireciona à página limpa; confirme o nome, login e foto apresentados.
4. Encerre e inicie novamente a aplicação para verificar a recuperação da sessão. Selecione **Desconectar** e confirme que o estado mudou. Se a revogação remota falhar, a página informará que apenas a remoção local foi confirmada; confira as conexões da Twitch.

Se `VOLLEYCUTS_PORT` for alterada, registre a mesma URI acima com a nova porta. O servidor continua vinculado exclusivamente a `127.0.0.1`; somente o callback aceita o Host `localhost`. O fluxo público com PKCE e escopo vazio foi exercitado na H01; a H01.1 corrigiu a validação de `scopes: null` e confirmou a recuperação da sessão existente. O código temporário de autorização pode aparecer no histórico do navegador ou em componentes externos ao aplicativo, apesar do redirecionamento limpo e das políticas `no-store` e `no-referrer`.

As credenciais são criptografadas pelo Windows DPAPI para o usuário atual antes de serem gravadas em `data/twitch-credentials.dpapi` (ou no diretório de dados configurado). Elas não são portáveis para outro usuário Windows. O arquivo de bloqueio impede que duas instâncias compartilhem o mesmo diretório de credenciais. Validação ocorre na inicialização e a cada 55 minutos; falhas temporárias são retomadas automaticamente com backoff e respeito aos limites informados pela Twitch. Um 401 pode provocar uma renovação, mesmo antes da expiração prevista. Quando o resultado de uma renovação é incerto, é necessária nova autorização. Não compartilhe o diretório de dados, capturas de tela de credenciais ou histórico de navegador. O aplicativo não registra detalhes de erros que possam conter segredos.

Os endpoints são `GET /api/v1/twitch/auth/status`, `POST /api/v1/twitch/auth/connect`, `GET /api/v1/twitch/auth/callback`, `POST /api/v1/twitch/auth/disconnect` e `GET /api/v1/twitch/account`. As operações de escrita exigem origem local e JSON; respostas nunca incluem tokens. A H01.1 confirmou autenticação real e recuperação após reinício sem ampliar permissões; monitoramento, captura, visão e clipes oficiais permaneceram desativados. Isso não homologa as demais integrações. Consulte [o relatório de homologação](docs/HOMOLOGATION.md).

Na validação Twitch, apenas `scopes: null` explícito representa uma lista vazia. Campo ausente, outros tipos e listas com itens inválidos são rejeitados; Client ID, identidade e expiração continuam obrigatórios. Em caso de falha, os logs diferenciam formato incompatível, comunicação, identidade, requisição rejeitada e erro inesperado por mensagens fixas. Nunca habilite logs HTTP detalhados nem copie corpos OAuth para diagnóstico.

## Monitoramento de transmissão (0.3.0, em revisão)

Em seu computador pessoal, após homologar a autenticação, acesse `http://127.0.0.1:8000/`. Informe o login Twitch ou a URL HTTPS do canal, ou use **Usar minha conta**. Salve o perfil de jogo e a preferência de monitoramento automático; em modo manual, selecione **Iniciar monitoramento**. A página atualiza os estados do supervisor e da live, título, jogo, espectadores, tempo e histórico. **Parar monitoramento** interrompe a observação sem afirmar que a live terminou. O modo automático é retomado na inicialização; a parada manual suspende a execução automática até reiniciar ou alterar a configuração.

Para homologar, use apenas um canal e uma transmissão que você esteja autorizado a acompanhar. Verifique canal offline, live já ativa, mudança de estado, desconexão, recuperação de rede e histórico após reiniciar. Compare os resultados com o estado real do canal. A autenticação foi validada na H01/H01.1; EventSub, monitoramento e este roteiro **ainda não foram homologados com Twitch real**.

A consulta Helix usa o ID do canal; EventSub fornece notificações de início e fim e o Helix reconcilia o estado. A consulta normal ocorre a cada 60 segundos e, em contingência, a cada 30 segundos. Uma sessão já observada como ativa só é encerrada após duas consultas offline bem-sucedidas separadas por pelo menos dois segundos, ou quando uma nova transmissão é confirmada. O campo `confirmed_offline_at` registra quando o aplicativo observou o encerramento, não a hora exata em que a Twitch o encerrou. Falhas de API, parada manual e perda de conexão nunca confirmam término. Notificações são dicas para consulta, pois podem chegar atrasadas; uma resposta antiga de uma sessão já encerrada não encerra uma sessão mais recente.

Quando o EventSub não estiver disponível, o status mostra `DEGRADED` e o Helix continua consultando a transmissão. Uma assinatura recusada ou revogada fica bloqueada para evitar repetições automáticas; após resolver a causa, selecione **Iniciar monitoramento** novamente para autorizar uma tentativa. Perda efetiva de autenticação interrompe o monitoramento e exige reconexão da conta.

Para futuros consumidores internos, `StreamMonitoringActivated` indica uma live confirmada disponível para observação, inclusive após reinício, retomada ou recuperação. O par `(broadcaster_id, stream_id)` identifica a live de forma estável, enquanto `activation_id` identifica cada ativação para deduplicação. Uma nova ativação não significa uma nova transmissão e não cria outro registro histórico. Esses eventos são emitidos em memória e não constituem uma fila persistente.

A migração SQLite versão 1 cria apenas configuração e histórico do monitoramento; credenciais permanecem protegidas separadamente. Os endpoints locais são `GET/PUT /api/v1/monitor/config`, `GET /api/v1/monitor/status`, `POST /api/v1/monitor/start`, `POST /api/v1/monitor/stop`, `GET /api/v1/monitor/sessions` e `GET /api/v1/twitch/channel`. Escritas exigem a origem local e JSON. Fechar o aplicativo encerra as tarefas de monitoramento sem finalizar sessões que não tenham encerramento confirmado.

## Clipes oficiais (0.4.0, em revisão)

A criação está desligada por padrão. Ao ativá-la, confirme separadamente que a Twitch pode publicar o clipe. O botão de permissões solicita `clips:edit` e `channel:manage:clips`; uma recusa mantém o monitoramento anterior. O canal monitorado deve pertencer à conta conectada. Configure duração de 5 a 60 segundos, download, diretório e limite de armazenamento; durante uma live confirmada, use **Gerar corte agora**. A biblioteca mostra o processamento, permite reproduzir, salvar, aprovar ou rejeitar e solicitar novo download. A duração e a janela efetivas dependem da Twitch.

As migrações SQLite 2 e 3 criam a fila e registram o prazo por solicitação, sem tokens ou URLs temporárias. Uma solicitação expira antes de ser enviada quando ultrapassa seu prazo configurável de 1 a 30 segundos (padrão 30), inclusive após reiniciar ou esperar pela autenticação. Um POST de resultado incerto fica em `UNKNOWN_OUTCOME` e não é repetido automaticamente; consulte a Twitch antes de solicitar outro. Clipes já criados com download manual aguardam sem ocupar a fila; ao solicitar download após timeout, uma nova consulta usa o ID existente e um novo prazo de até 60 segundos. O intervalo mínimo é 15 segundos. Arquivos usam identificadores internos, transferência em streaming limitada, verificações estruturais MP4 e publicação atômica sem sobrescrita. O limite cobre arquivos gerenciados e não impede outros programas de consumir espaço. A validação estrutural não garante que o vídeo seja decodificável.

A URL temporária é aceita somente no host HTTPS atualmente exemplificado pela Twitch (`production.assets.clips.twitchcdn.net`), com DNS público e verificação a cada redirecionamento. A API não garante esse hostname: outros hosts, respostas chunked ou sem Content-Length serão recusados até revisão. Não são enviados tokens OAuth ao servidor de mídia. `editor:manage:clips` para canais de terceiros e criação por VOD ficam para missões futuras.

**Homologação pessoal futura:** em seu próprio computador e numa live que você possa usar, conecte a conta proprietária, conceda os dois escopos, monitore a live, confirme o consentimento e gere um clipe de teste. Compare título e duração na Twitch, aguarde o download, reproduza e reinicie o aplicativo para verificar a biblioteca. Teste uma recusa de permissão e uma interrupção; não compartilhe URLs temporárias ou credenciais. Esta integração ainda não foi homologada com a Twitch real.

A API local oferece `GET/PUT /api/v1/clips/config`, `POST /api/v1/clips/create`, `GET /api/v1/clips`, `GET /api/v1/clips/{id}`, `GET /api/v1/clips/{id}/media` e ações POST `retry-download`, `approve` e `reject`. As mesmas proteções locais de Host, origem e JSON se aplicam às escritas.

## Captura local (0.5.0, em desenvolvimento)

A Missão 05.1 adicionou captura sintética local com FFmpeg e indexação SQLite. A Missão 05.2 adicionou retenção circular em bytes e duração, reservas internas de janela, identificação de descontinuidades e métricas no dashboard/API. A Missão 05.3 adiciona cortes MP4 locais de 5 a 60 segundos e janelas com pré/pós-evento, fila persistente limitada e biblioteca unificada. Use **Gerar corte local** após acumular mídia suficiente; acompanhe a fila e reproduza, baixe, aprove ou rejeite pela biblioteca. As rotas são `POST /api/v1/capture/clips`, `GET /api/v1/capture/jobs`, `GET /api/v1/capture/jobs/{id}` e `POST /api/v1/capture/jobs/{id}/cancel`. O buffer inicia em 180 segundos e 512 MiB. Captura exige consentimento e permanece desabilitada por padrão. A validação é feita com mídia sintética; não houve homologação com Twitch real. Consulte [docs/CAPTURE.md](docs/CAPTURE.md) para limites, recuperação, dependências e comando do teste prolongado.

## Reconhecimento visual (0.6.0, em revisão)

A análise visual é opcional e permanece desativada por padrão. Consome somente segmentos do buffer existente; não abre outra transmissão. O perfil `just-volleyball` inicia sem coordenadas de HUD e com estado `UNCALIBRATED`. Use uma fonte própria autorizada para definir regiões e comparar os recortes, pré-processamento e OCR na seção provisória do painel. Configuração do usuário não representa reconhecimento homologado do jogo.

No ambiente virtual, instale as versões fixadas com `python -m pip install --no-deps --no-build-isolation -e '.[vision]'` após instalar as dependências do lock, e execute `python scripts/install_vision_data.py` para obter o modelo inglês oficial verificado por SHA-256. OpenCV headless 5.1.0.95, NumPy 2.5.5 e tesserocr 2.13.0 são opcionais na distribuição base; os wheels Windows do último incluem Tesseract 5.5.4. O modelo não é versionado no Git. Ferramentas ausentes são informadas sem impedir o aplicativo de iniciar.

A migração SQLite 8 guarda perfis, configurações, watermark e eventos, sem imagens. O contrato prepara eventos futuros; apenas `SCORE_CHANGED` e `VISUAL_MARKER` são emitidos nesta implementação. Não há cortes automáticos. Consulte [docs/DETECTION.md](docs/DETECTION.md) para comportamento, limites, calibração e validação real pendente.

## Licença

[MIT](LICENSE). VolleyCuts é independente e não é afiliado à Twitch ou aos desenvolvedores dos jogos. Dependências, modelos e mídias possuem licenças próprias.
