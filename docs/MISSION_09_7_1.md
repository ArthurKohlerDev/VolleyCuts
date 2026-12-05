# Complemento 09.7.1 — acesso direto à VOD pública

Versão 0.6.0 experimental. **Em revisão; critério técnico de mídia comprovado na VOD
autorizada. PR #16 em rascunho, sem merge, homologação ou integração.**
Continuação na branch `mission/09.7-vod-highlights`, sobre `9241e58`. O PR estava aberto
em rascunho e a CI desse commit estava aprovada antes deste complemento. A instalação
em uso, credenciais, bancos e MP4s anteriores não foram utilizados ou modificados.

## Prova técnica antes da integração

O operador indicou e autorizou expressamente uma VOD pública própria nesta conversa.
O link, imagens, perfil de calibração, relatórios completos e MP4s reais ficam somente
em `.tmp/mission-09.7.1/`, ignorados pelo Git. Este relatório omite canal e ID reais.

Usado Streamlink **8.6.3**, já fixado no projeto. O caminho de VOD da versão instalada
obtém acesso público sem executar o fluxo de client-integrity usado pelo LIVE. Foram
usados o adaptador Twitch e o parser HLS existentes, com transporte restrito próprio.
Nenhum cookie de navegador, token OAuth da instalação ou login real foi lido.

Descoberta: **21.297,059 s (aproximadamente 5h55), 2.130 segmentos, 720p60** e zero
descontinuidades declaradas. Foram recuperadas janelas de cinco segundos no início,
meio e fim, descartados os temporários e obtido novamente o manifesto. A segunda
recuperação produziu exatamente os mesmos hashes SHA-256 dos segmentos.

O primeiro teste revelou que seek direto em TS concatenado não produzia duração
confiável no meio da gravação. Isso foi tratado como falha da prova. A correção é
normalizar **somente a janela** para MP4 com stream copy antes de usar clips.vod.
A normalização mantém o mesmo deslocamento em áudio e vídeo; não recodifica a VOD.

Reteste real aprovado:

| Janela global | Primeiro segmento | Origem PTS de vídeo | MP4 validado |
|---|---:|---:|---:|
| 2,000–7,000 s | 0 | 62,021 s | 5,000 s |
| 10.649,7795–10.654,7795 s | 1.064 | 62,021 s | 5,000 s |
| 21.287,809–21.292,809 s | 2.128 | 62,021 s | 5,000 s |

Variação da origem: aproximadamente `6,4e-13 s`, erro de ponto flutuante. Três MP4s
H.264/AAC passaram por probe, estrutura, duração, limites A/V e decodificação completa.
Foram 14 requisições e 55.207.228 bytes recebidos, incluindo descoberta e recuperação
repetida. Isso comprova acesso e correspondência temporal **nessa VOD**, não homologação
geral de todos os formatos Twitch. Só depois dessa prova foi iniciada a integração.

## Operação pelo painel

1. Usar instalação de homologação separada, com as dependências opcionais já previstas
   no projeto, conta Twitch conectada, perfil OCR salvo e destino da 09.6 configurado.
2. Parar o modo LIVE e aguardar os cortes pendentes.
3. Em **Analisar VOD**, colar `https://www.twitch.tv/videos/ID`, confirmar a autorização,
   escolher perfil, quantidade 1–20 (padrão 10) e duração 5–60 s (padrão 30).
4. Clicar **ANALISAR VOD**. A API verifica metadados oficiais e proprietário pela conta
   conectada. O worker verifica separadamente se a mídia pública está acessível.
5. Acompanhar título/duração, progresso, momentos, aprovados, selecionados e MP4s.
   Manter o computador ligado. A seleção ocorre somente depois de analisar toda a gravação.
6. Revisar os clipes com origem **VOD Twitch**, ID e início na gravação na Biblioteca.
   Reprodução, download, aprovação e rejeição usam os serviços existentes.

MP4 local mantém seu botão e fluxo. CANCELAR ANÁLISE atende ambas as origens.
Repetir a mesma VOD/configuração retorna o job anterior. A opção de nova análise
intencional gera outro job e outros IDs, preservando os arquivos já finalizados.

## Acesso e segurança das requisições

Metadados de produção: Helix Get Videos pelo AuthSession existente, sem transferência
das credenciais para o worker. Mídia: mecanismo de reprodução pública do adaptador
Streamlink; ele usa interfaces do player que não constituem uma API oficial estável.
A versão é conferida e mudanças incompatíveis falham explicitamente.

O worker é um processo próprio sob ProcessTree. URLs temporárias e tokens de reprodução
ficam apenas em sua memória; o protocolo devolve índices, tempos, hashes e contagens.
Sua saída de diagnóstico é descartada e seus logs são desabilitados. Não escreve
credenciais ou URLs no SQLite, nos relatórios públicos ou nos argumentos de FFmpeg.

- HTTPS, porta 443, sem userinfo/fragmentos, sem proxy de ambiente ou headers de cookies
  e autorização. Certificado e SNI continuam sendo verificados pelo hostname original.
- TCP conecta a IP público previamente resolvido e fixado, evitando uma segunda resolução
  durante a conexão. Respostas DNS com endereço interno/local são recusadas.
- Somente os endpoints fixos de acesso Twitch e o manifesto do ID solicitado são permitidos.
  URLs CDN precisam vir desse manifesto, usar domínios Twitch/CloudFront compatíveis e
  ser registradas individualmente. Segmentos ficam na mesma origem/diretório da variante.
- Redirecionamentos são recusados. Manifestos abertos, sequência inicial incompleta,
  chaves de criptografia, fMP4/MAP, byte ranges e áudio externo são recusados.
- ID da VOD no acesso deve coincidir. Restrições de assinante ou acesso negado encerram
  a tarefa; não se muda URL de segmentos silenciados nem se desabilita proteção/anúncios.
- Rede: até três tentativas por segmento, prazos de conexão/leitura e 60 s por comando
  do worker; 50.000 requisições e 64 GiB recebidos por tarefa. Sem loop de reconexão.

## Duas fases e disponibilidade dos trechos

**A — análise:** manifesto fechado, qualidade H.264/AAC até 720p, duração até 12 h,
22.000 segmentos e 256 grupos de continuidade. Downloads de até 32 MiB por segmento,
com apenas um próximo segmento em espera. Um decoder sequencial lê desde o início
do segmento, sem seek em TS, e entrega um frame por vez a 3 FPS, até 960×540.
Reinicialização dos filtros fica desativada para manter o relógio quando o H.264
muda de resolução dentro de um TS. A escala de saída continua fixa e o decoder tem
limite de 8.847.360 pixels por imagem; codecs e tempos incompatíveis são recusados.

OCRProcess, VisualDetector, ActivityAnalyzer, highlights-1, posicionamento e ranking
global da 09.7 são reutilizados. O cache OCR tem até 128 resultados e só reutiliza uma
observação quando **todos os pixels de todas as regiões OCR são idênticos**. Alterações
fora do placar continuam sendo avaliadas pelo ActivityAnalyzer a cada frame. Confiança
não é aumentada, valores ausentes não são inventados e o limiar de seleção continua 60.

Para cada segmento são persistidos hash, intervalo global, grupo e PTS medidos, sem URL.
Origens PTS são conferidas dentro de cada grupo; mudanças incompatíveis de formato,
duração, lacunas nos pacotes ou tempos A/V interrompem o processamento. Mudanças de
grupo reiniciam o contexto visual e as janelas ficam limitadas ao grupo correspondente.

**B — renderização:** após EOF, ordenar todos os candidatos, eliminar sobreposições e
selecionar até N. Obter novamente o manifesto e conferir sua identidade. Recuperar
somente os segmentos que cobrem cada janela selecionada; seus hashes precisam ser os
mesmos registrados na fase A. Normalizar a janela com stream copy e chamar clips.vod
para o MP4 final. Verificar novamente duração, codecs, estrutura, decodificação e A/V.

Manifestações de acesso/identidade são renovadas também a cada 100 segmentos. O arquivo
integral da VOD não é criado. A migração aditiva **15** acrescenta o registro de evidências
`vod_source_segments`; os candidatos e clips da 09.7 continuam nas mesmas tabelas.

## Recursos, cancelamento e recuperação

Uma tarefa por instância de dados, uma renderização; controles LIVE e alteração de
armazenamento permanecem bloqueados enquanto há VOD ativa. O início remoto verifica
ocupação antes de consultar a Twitch. Nenhum motor ou buffer de LIVE foi modificado.

Temporários em `data_dir/vod_temp/ID-do-job`, separados do buffer: na análise, dois slots
de até 32 MiB; na renderização, um TS e um MP4 normalizado de até 128 MiB cada. Reserva
inicial de 512 MiB livres no disco temporário. Há um frame RGB por vez em Python, cache
OCR limitado, decoder/filtro com um thread e encoder final com dois threads.

Cancelamento fecha decoder, OCR e worker de rede antes de remover os nomes temporários
exatos do job. Reinício marca tarefa interrompida e limpa somente esses arquivos em
diretórios de jobs registrados. Arquivos estranhos não são apagados. Publicações finais
são preservadas e podem ser adotadas pela recuperação da 09.7. Não há retomada automática
do scan após encerrar o processo; uma nova análise exige ação explícita.
Se o diretório temporário já existir antes do início, a tarefa é recusada sem executar
limpeza sobre ele. A propriedade do cache só é assumida depois de criar o novo diretório.

O destino definitivo conserva quota, reserva livre e identidade do volume da 09.6.
MP4 final usa publicação sem sobrescrita. Troca/ausência de HD não redireciona a saída.

## Testes e evidências

Comandos locais, Python 3.12, dependências existentes e ferramentas/modelo fixados:

```text
python -B scripts/probe_twitch_vod.py --url LINK_AUTORIZADO --consent --tools PASTA_FFMPEG --report NOVO_RELATORIO
python -B -m pytest -q -p no:cacheprovider tests/unit tests/integration/test_monitor.py tests/integration/test_clips.py tests/integration/test_capture_http.py tests/integration/test_vision_http.py
python -B -m pytest -q -p no:cacheprovider tests/unit/test_twitch_vod_access.py tests/integration/test_twitch_vod_pipeline.py tests/integration/test_vod_native.py
python -B -m ruff check --no-cache .
python -B -m ruff format --check .
python -B scripts/check_javascript.py
```

**437 testes de regressão local aprovados em 91,64 s.** **44 testes no lote final de
mídia aprovados em 115,22 s**, incluindo os dois casos ID3/lacuna A/V. O lote nativo
anterior passou em 42 casos/57,41 s. Há sobreposição entre lotes; não somar os totais.
Há um aviso Starlette/AnyIO preexistente. Testes automáticos usam transporte de fixture;
nenhuma consulta à VOD real ocorre automaticamente na CI.

Cobertura nova: SSRF/host/origem/diretório, DNS interno, IP fixado com TLS original,
cookies/credenciais/proxy, redirecionamento, limites, tentativas de rede, criptografia,
arquivo incompleto, sequência, descontinuidade, identidade/assinatura de acesso, hash
divergente, cache OCR exato e limitado, cancelamento e limpeza. HLS sintético real passa
por análise completa, classificação, recuperação, normalização, MP4 e Biblioteca.
Um marcador de cor/áudio verifica recorte cruzando segmentos com PTS não zero.
O caminho MP4 local da 09.7 foi reexecutado com FFmpeg/OCR reais e passou.
Após a falha longa descrita abaixo, **42 testes do adaptador passaram em 0,96 s**,
incluindo três novos casos de repetição limitada, falha persistente e cancelamento.
O lote seguinte passou em **46 casos/0,92 s**, incluindo renovação de conexões e
ausência de repetição para acesso negado, vídeo ausente e limite de requisições.
O reteste de preservação passou em **47 casos/1,79 s**, com diretório/arquivo anterior
recusado sem exclusão. Com o caso posterior de resolução variável, a união dos JUnits
locais contém **453 casos distintos aprovados**, sem somar repetições.

A CI Windows do primeiro incremento (`f13c79f`, run 47457522037) teve **556 aprovados,
uma falha, um soak opcional ignorado e um aviso**, em 1.124,61 s. A falha foi em
`test_log_format_and_redaction`: a importação Streamlink dos novos testes deixava nomes
globais de log em minúsculas. Os testes de mídia nativa/HLS, MP4 e LIVE passaram nessa
execução. Não se apresenta essa CI como verde. Os dois módulos novos agora restauram
os nomes de log ao encerrar suas fixtures de módulo; o logger do produto não foi alterado.
Reteste na ordem HLS → fundação → adaptador: **65 aprovados/24,18 s**, incluindo a falha
anterior. A CI do commit corrigido precisa ser conferida separadamente.
Conferida a [CI de `833beaa`](https://github.com/ArthurKohlerDev/VolleyCuts/actions/runs/47460346136):
**565 aprovados, um soak opcional ignorado e um aviso**, em 1.368,81 s. Dependências,
JavaScript, Ruff e suíte completa aprovados, incluindo regressões LIVE/MP4 e pipeline HLS.
Essa CI antecede a correção de resolução de `31f4b03`; não é apresentada como CI desse commit.

CI de `31f4b03` aprovada: **566 aprovados, um soak opcional ignorado e um aviso**, em
1.160,26 s. [CI do último código, `5720428`](https://github.com/ArthurKohlerDev/VolleyCuts/actions/runs/47463559851):
**566 aprovados, um soak opcional ignorado e um aviso**, em **1.250,23 s**. Todos os checks
de dependências, JavaScript, Ruff e regressão passaram. O último commit apenas de relatórios
usa `[skip ci]`, a pedido do operador para encerrar testes extras do bot; a política do
workflow não foi alterada e a evidência de CI corresponde ao código acima.
[Contagens e hashes dos JUnits](MISSION_09_7_1_VALIDATION.json).

Navegador, instalação separada e HLS sintético de 120 s: link → ANALISAR VOD → leitura
integral → 8 candidatos/2 aprovados/2 selecionados → 2 MP4s de 30 s na Biblioteca.
O player exibiu 640×360, duração 30 s, `readyState=4`, sem erro e avanço de 3,157 s.
Botões Twitch/local ficaram bloqueados durante a tarefa e disponíveis ao finalizar.
Origem, ID e início da gravação apareceram nos detalhes. Servidor e aba encerrados.

O ensaio real de cancelamento inicialmente falhou antes do primeiro segmento:
a verificação adicional de lacunas pressupunha duração em pacotes ID3 da Twitch.
Corrigido para examinar apenas áudio/vídeo e coberto por teste de ID3 sem duração
e rejeição de lacuna A/V. Reteste com worker público real: um segmento/10 s analisados,
cancelamento em **0,047 s**, estado CANCELED, zero clipes e diretório temporário removido.

### VOD real autorizada — resultado e investigação

**Execução integral aprovada**, desde o início em diretório novo, com backend `31f4b03`:

| Evidência | Resultado |
|---|---:|
| Duração analisada / segmentos | 21.297,059 s / 2.130 de 2.130 |
| Candidatos / acima do limiar 60 | 526 / 411 |
| Selecionados / MP4s READY | 10 / 10 |
| Duração / bytes finais | 10 × 30 s / 189.199.704 bytes |
| Leituras OCR / cache / reinícios | 31.277 / 32.615 / 0 |
| Tempo de relógio, incluindo render | 3.374,703 s (56 min 15 s) |
| Payload recebido, incluindo recuperação | 16.874.168.210 bytes |

Toda a duração foi percorrida a 3 FPS. A seleção global foi recalculada e coincidiu
com os dez arquivos: oito notas 76 e duas notas 75. Intervalos selecionados cobrem
momentos entre aproximadamente 37 min e 5h49 da gravação. Os outros candidatos ficaram
em LIMIT (372), OVERLAP (29) ou BELOW_THRESHOLD (115); não se preencheram clipes artificiais.

Origem PTS de vídeo em todos os segmentos: aproximadamente 62,021 s, variação inferior
a `2e-12 s`. Maior diferença A/V na origem: 0,020667 s no início e 0,020999 s no fim.
Os dez MP4s H.264/AAC de 1280×720 passaram em duração, estrutura, decodificação completa,
pacotes/PTS e A/V; hashes SHA-256 no HD e no HTTP coincidiram nos dez. Range retornou
206; download retornou 200. O cache temporário do job foi removido, sem arquivo integral.

Biblioteca real isolada, sem sessão Twitch: dez disponíveis, dez aguardando revisão.
Um MP4 de 30 s reproduziu em 1280×720, `readyState=4`, erro ausente e avanço observado
de 17,265 s. Não houve aprovação automática. Aba e servidor de conferência foram encerrados;
a solicitação temporária para manter o computador acordado também foi liberada.

Reconferência independente ao retomar a missão, sobre os mesmos arquivos: os dez
hashes SHA-256 e tamanhos coincidiram com este manifesto; os dez decodificaram do início
ao fim sem erro, em H.264/AAC 1280×720 e 30,000 s, com áudio começando em cerca de
`-0,021 s` e ambos os fluxos terminando em cerca de `30 s`. O banco confirma um job
`SUCCEEDED`, 526 candidatos, 2.130 segmentos de origem e dez clipes `READY` em
`PENDING_REVIEW`. Os 53 testes nativos de VOD e a regressão local de 447 testes passaram
nesta reconferência.

[Manifesto sanitizado com intervalos, notas, PTS, tamanhos e hashes](MISSION_09_7_1_EVIDENCE.json).
Os dez arquivos permanecem localmente em
`.tmp/mission-09.7.1/authorized-full-05/data/clips/originals`, fora do Git. Credenciais da
instalação em uso não foram lidas; sua configuração, bancos e arquivos anteriores foram
preservados. O histórico das falhas que levaram
ao incremento validado está preservado a seguir; não são apresentados como scans aprovados.

Prova temporal aprovada antes da integração. A primeira execução integral otimizada
falhou com `ocr_processing_failed` depois de **12.160 s/1.216 segmentos**, 294 candidatos,
262 acima do limiar e zero MP4s; durou 10.912,875 s de relógio. Não foi uma execução
aprovada. O segmento 1.216 foi recuperado novamente e passou com OCR recém-iniciado:
30 frames, 29 leituras/1 cache hit, leitura máxima de 0,125 s. Isso não permite atribuir
uma causa exata à falha anterior; a hipótese de falha transitória permanece explícita.
Diagnóstico posterior do log de energia: a máquina entrou em suspensão e voltou
aproximadamente 1 h 52 min depois, no mesmo segundo em que o OCR falhou. Isso é
compatível com vencimento do prazo durante a suspensão; não prova uma falha nativa
do OCR nem incompatibilidade do segmento. O novo ensaio usa uma solicitação temporária
de execução do Windows para evitar suspensão automática, liberada ao terminar ou
em até duas horas, sem mudar o plano de energia ou a instalação do produto.

Acrescentada uma única repetição do **mesmo frame**, com reinício do worker OCR, somente
para `ocr_processing_failed`, e no máximo **dois reinícios por tarefa remota**. Mantidos
os prazos existentes de 5 s por leitura e 10 s por inicialização. Não se pula frame,
inventa resultado ou aumenta confiança. Falha persistente encerra e cancelamento não
é repetido. O OCR/LIVE e o caminho MP4 local não foram modificados. O runner isolado
também passou a gravar o status terminal, evitando arquivo de status ativo desatualizado.

O reteste seguinte encerrou com `vod_network_unavailable` após 1.410 s de mídia,
em 135,219 s de relógio, sem clipes. Os três segmentos seguintes foram recuperados
em outro diagnóstico, todos com HTTP 200. A rede agora tem três tentativas limitadas,
esperas de 0,5/2 s e descarte das conexões persistentes antes da nova tentativa; cada
nova conexão mantém pinagem DNS/TLS. Comando limitado a 60 s, sem mudar cotas totais.
401/403, 404 e 429 continuam terminais e não são repetidos. Não há repetição infinita.

O ensaio seguinte foi iniciado do começo em outro diretório, escolhendo até dez clipes
de 30 s. O perfil OCR foi calibrado em frame autorizado, sem ler o banco da instalação.
As execuções anteriores e suas evidências foram preservadas.
O ensaio seguinte chegou a 12.690 s/1.269 segmentos, em 1.831,5 s de relógio, e falhou
em `vod_frame_count`, sem MP4s. O segmento de 11,863 s tinha PTS monotônicos, A/V válido,
mas mudava internamente de 1280×720 para 1920×1080 e de volta. A reinicialização padrão
do filtro FFmpeg zerava STARTPTS/fps e entregava somente 14 dos 36 frames esperados.
O [manual do FFmpeg](https://ffmpeg.org/ffmpeg.html#Main-options) documenta que mudanças
de resolução/formato podem reinicializar os filtros e perder seu estado e frames em espera.

Correção exclusiva do sampler Twitch: manter os filtros ativos durante a mudança
compatível de resolução, com escala fixa e limite de pixels. Prova nesse segmento:
**36 frames**, grade PTS de 1/3 s com erro de impressão inferior a 0,000001 s; janela
normalizada e MP4 de **8 s, 1280×720, H.264/AAC**, decodificação completa e A/V aprovados.
O renderer compartilhado permaneceu inalterado. A regressão sintética muda resolução
duas vezes, verifica 36 amostras e as cores nos segundos 1/3/7 do MP4 recortado.
O primeiro fixture concatenado tinha contadores TS reiniciados e foi corretamente
recusado; a construção sintética passou a remuxar esses contadores, sem relaxar o decoder
de produção. **5 testes aprovados/15,37 s** no reteste, incluindo os pipelines HLS,
marcador A/V, resolução variável e isolamento de log. Nova execução desde o início.
O operador forneceu autorização para esta gravação; OAuth/Helix reais não foram
exercitados nessa execução técnica. A rota do painel mantém a checagem Helix de canal
e é testada com autenticação de fixture separadamente, sem representar isso como OAuth real.

**O critério técnico link → análise integral → ranking → MP4s no HD foi comprovado nesse
ensaio autorizado, sem download manual.** A rota do painel foi exercitada com autenticação
de fixture e HLS sintético; a execução real usou consentimento explícito do operador.
Isso não substitui homologação de login/Helix reais no painel, avaliação esportiva ou merge.

## Referências e limitações

- [Twitch Get Videos](https://dev.twitch.tv/docs/api/videos/).
- [Streamlink 8.6.3 Twitch](https://streamlink.github.io/cli/plugins/twitch.html).
- [Código do adaptador Twitch fixado](https://github.com/streamlink/streamlink/blob/8.6.3/src/streamlink/plugins/twitch.py).
- [Parser/stream HLS](https://streamlink.github.io/api/stream.html).

Suporte inicial a arquivo público finalizado H.264/AAC em TS, incluindo as mudanças
compatíveis de resolução verificadas. Não homologa VFR arbitrário, outros codecs/arranjos
HLS, mídia restrita, desconexão física do HD ou
qualidade esportiva. O modelo continua experimental; avaliação em amostra anotada,
revisão humana e integração permanecem pendentes.
