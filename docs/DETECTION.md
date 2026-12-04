# Detecção de destaques

## 09.5 — medidas de atividade e relevância experimental

O bot passa a usar highlights-1 para novos candidatos de intervalos LIVE_WINDOW,
separando confiança OCR da nota de destaque. Movimento, duração/continuidade, áudio
relativo opcional e contexto são evidências explicáveis, sem ataques/bloqueios/defesas
ou rallies verdadeiros identificados. Os pesos propostos antigos abaixo não representam
detectores implementados. Regras, custos, comparação controlada e protocolo de anotação
estão em [MISSION_09_5.md](MISSION_09_5.md); métricas esportivas reais continuam pendentes.


## Estratégia incremental
1. Detectar mudança de placar, início/fim de rally e marcas visuais verificáveis em Just Volleyball, com ROI configurável e OCR/visão computacional.
2. Analisar energia de áudio, variações relativas ao baseline e reações, sem exigir fala ou microfone isolado.
3. Usar chat opcional: volume relativo, bursts, mensagens agregadas; nenhuma penalidade por ausência de público.
4. Adicionar eventos semânticos (ataque, bloqueio, defesa, jogada engraçada) somente após comprovação em amostra anotada; modelos locais opcionais se heurísticas não bastarem.

Cada detector entrega tipo, tempo da mídia, confiança, fonte e versão. Não presumir que OCR identifica tipo de ataque ou que pico de áudio prova uma boa jogada.

## Pesos experimentais
| Sinal | Peso |
|---|---:|
| Ataque decisivo | 25 |
| Bloqueio | 25 |
| Defesa difícil | 25 |
| Rally longo | 20 |
| Ponto | 15 |
| Vitória | 30 |
| Virada | 25 |
| Reação intensa | 20 |
| Pico de chat | 15 |
| Jogada engraçada | 20 |

Proposta: agregar pesos multiplicados pela confiança, limitar contribuição repetida por tipo e saturar em 100; calibrar com dados reais. 0–39 ignorar, 40–59 regular, 60–79 bom, 80–94 excelente, 95–100 destaque. Marcação manual pode criar candidato independente do score. Agrupar eventos do mesmo rally e intervalos sobrepostos; cooldown 15 s inicial sem descartar automaticamente destaque distinto.

## Janela de corte
Usar PTS, início/fim do rally quando disponíveis; alvo 30 s com contexto anterior e posterior. Reservar segmentos até o pós-evento, ajustar janela e marcar lacunas. Para cortes oficiais respeitar 5–60 s. Não esticar artificialmente trechos nem gerar duplicatas ao reconectar.

## Validação
Montar conjunto de lives autorizadas, com anotações de início/fim, categoria e relevância humana. Separar sessões para ajuste e avaliação; evitar frames da mesma sessão nos dois conjuntos. Correspondência inicial proposta: sobreposição temporal IoU >=0,5 e um candidato por evento, revisar limiar antes do teste. Medir recall = destaques encontrados/destaques anotados; precisão de aprovação = cortes aprovados/cortes avaliados; duplicados = candidatos redundantes/total. Reportar tamanho da amostra, falsos positivos, negativos e desempenho. Metas v1: recall >=80%, aprovação >=70%, duplicados <5%. São metas, não resultados. Testar overlays, mudanças de resolução, menu, pausa, áudio silencioso e chat ausente.

## Edição
Vertical 1080x1920, preferir gameplay legível com layout que preserve placar e bola, fundo desfocado opcional; horizontal como alternativa. Legendas locais revisáveis, branding configurável, títulos/tags sugeridos. Não exigir webcam; não aplicar zoom que elimine ação importante. Design visual final e presets dependem de aprovação.


## Motor visual 0.6.0 — em revisão

O módulo `vision` separa contratos e perfis, extração, pré-processamento, OCR, detectores temporais, diagnóstico e serviço. A extração usa FFprobe para selecionar índices de frames e seus PTS reais; FFmpeg decodifica apenas os índices escolhidos de um segmento reservado. A fila de segmentos tem duas vagas, a de frames começa com seis, e o atraso descarta os itens antigos sem bloquear a captura. A reserva é liberada depois do encerramento dos helpers de leitura. Um processo OCR persistente separado usa o mesmo supervisor de Job Objects, protocolo com limites, timeout e saídas sanitizadas. Tesseract/OpenCV ficam limitados a um thread nativo.

Os perfis aceitam até quatro regiões normalizadas, com tipo numérico ou máscara HSV, contraste, escala, limiarização, redução de ruído e inversão explícitos. O placar exige dois valores numéricos dentro dos limites, confiança mínima e confirmação em pelo menos dois frames (padrão três). A inicialização confirma uma referência sem emitir pontos. Incrementos plausíveis e reset para o valor configurado produzem SCORE_CHANGED com a primeira observação posteriormente confirmada; não significam automaticamente POINT_SCORED. Menus, OCR ausente, novo grupo/época/transmissão e lacunas longas reinicializam a referência. Marcadores de cor configurados produzem VISUAL_MARKER após confirmação temporal. Ataque, defesa, bloqueio, rally e vitórias não possuem detectores validados e não são emitidos.

A migração 8 guarda no SQLite somente configuração, perfis, progresso e eventos confirmados; não guarda os frames. O watermark evita reprocessamento após reinício, e IDs determinísticos deduplicam eventos. A retenção limita eventos a sete dias e cinco mil registros, perfis a dezesseis e prévias a uma imagem em memória com token de sessenta segundos. A API não aceita caminhos de imagens do navegador.

### Dependências e licenças

Versões selecionadas por metadados oficiais para Python 3.12/Windows x64: [OpenCV headless 5.1.0.95](https://pypi.org/project/opencv-python-headless/5.1.0.95/) (OpenCV Apache-2.0, empacotamento MIT e licenças das bibliotecas incluídas), [NumPy 2.5.5](https://pypi.org/project/numpy/2.5.5/) (BSD-3-Clause e licenças permissivas dos componentes incluídos), [tesserocr 2.13.0](https://pypi.org/project/tesserocr/2.13.0/) (MIT, com Tesseract Apache-2.0 e bibliotecas do wheel). A documentação oficial do tesserocr confirma que seus wheels Windows x64 incluem Tesseract/Leptonica; não se usa serviço OCR externo. O modelo inglês `tessdata_best` vem do commit `e2aad9b983032bb1beff9133104a67cdbb87ca4d`, SHA-256 `8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba`, licença Apache-2.0. Consultar os avisos das dependências antes de redistribuir os binários; o repositório não os incorpora.

A instalação padrão do modelo é `share/tessdata` dentro do ambiente Python. É possível indicar outro diretório local pelo ambiente `VOLLEYCUTS_TESSDATA_DIR`; essa opção não existe na API do navegador. O aplicativo inicia com a visão desativada mesmo sem essas dependências. A inicialização do OCR verifica também o carregamento real do engine, além da presença do pacote/modelo.

### Calibração futura com transmissão própria

Somente em computador pessoal e com fonte autorizada: habilitar a captura existente, aguardar segmentos validados e obter um frame pelo painel. Selecionar o perfil Just Volleyball, desenhar as regiões do placar e ajustar os limites/pré-processamento no JSON. Testar, comparar a região original e processada e conferir os valores/confianças. Salvar configurações como USER_CONFIGURED e iniciar a análise. Repetir em menus, placar estável, reset, pontos, diferentes resoluções e contrastes. Anotar os eventos esperados antes de comparar resultados. O estado USER_CONFIGURED registra configuração e não homologação do jogo. Nenhuma amostra real autorizada foi fornecida nesta missão; o perfil real continua não validado.

### Continuidade

O checkout de trabalho mantém HEAD antigo porque `.git` é somente leitura. A base confirmada é `efcdb68824b31207110e1c53eea16e2ede1e9212`; os arquivos correspondiam à árvore remota antes da Missão 06. O desenvolvimento é publicado na branch `mission/06-visual-detection`, criada dessa base. Em outro computador, usar clone novo e selecionar essa branch; conferir o commit indicado no PR. Não copiar bancos, credenciais, logs, modelos temporários ou mídia deste ambiente. `Desing/` permanece fora desta missão.


### Limites operacionais

A frequência começa em 3 FPS e aceita 0,5–6 FPS. Frames são limitados a 960×540, segmentos de análise a seis segundos e seleções a 36 frames por segmento. A entrada/saída do OCR fica limitada a 3 MiB por mensagem; inicialização tem dez segundos e análise por frame cinco segundos. Os helpers de probe/decode possuem limites próprios de dez/quinze segundos. Falhas consecutivas interrompem a análise e deixam a captura independente. A fila descarta frames antigos ao atrasar; o contador de segmentos descartados distingue mídia não decodificada de frames efetivamente extraídos. Reservas são mantidas somente durante leitura/decode, não durante OCR.

A confiança é a medida fornecida pelo OCR, não uma probabilidade calibrada. Menus ou valores fora dos limites não são convertidos em pontuação. A baseline é restabelecida após nova execução, nova transmissão/época/grupo ou perda prolongada de observações; pontos durante essa lacuna não são inferidos. Presença e ausência de marcadores precisam de confirmação temporal para evitar rearme por um frame oscilante. Somente SCORE_CHANGED e VISUAL_MARKER são emitidos, sem interpretação de ponto, ataque ou vitória de jogo real.

### Evidência sintética local (2026-12-01)

A fonte foi produzida integralmente por fixtures do projeto: placar estável 10×8, alteração para 11×8 aos 6 s, reset 0×0 aos 12 s, 1×0 aos 18 s, menu dos 24 aos 28 s e 2×0 aos 34 s. Houve indicador vermelho entre 8 e 10 s, contraste reduzido e ocultação parcial. O perfil real Just Volleyball não foi usado como referência nem recebeu coordenadas por esses testes.

Na execução local registrada, os quatro SCORE_CHANGED e um VISUAL_MARKER esperados foram detectados, com zero eventos extras ou ausentes nessa amostra pequena. Valores, tipos e timestamps foram comparados com a programação da fonte, usando tolerância de 0,4 s para o primeiro frame posteriormente confirmado. IDs foram únicos. Foram processados 108 frames, com zero descartes de frames/segmentos e zero falhas de extração/OCR. A maior latência da fila mais OCR foi 0,234 s. Da solicitação inicial de captura à entrega de cada evento, descontado seu offset na fixture, observaram-se 18,203 / 18,047 / 18,156 / 18,047 s; essa medida inclui a preparação/probe do demuxer da fonte PNG e o fechamento dos segmentos. Ela não equivale à latência de uma transmissão Twitch.

A amostragem dos processos do teste (incluindo o processo de teste, captura, helpers e renderização) observou 17,266 CPU s e pico individual de working set de 111.104.000 bytes. A mídia retida observada ocupou 405.328 bytes após a retomada, e o MP4 manual de cinco segundos 97.634 bytes. O teste levou 72,95 s, manteve retenção circular com remoções, exportou um corte manual durante a análise, testou prévia/calibração por HTTP e retomou captura em nova época sem fabricar um evento de inicialização. Reservas foram liberadas e os processos supervisionados encerrados. Amostragem pode perder auxiliares curtos e não representa memória agregada nem previsão para outro notebook.

Foram usados testes reais de OCR e mídia, além de mocks nos contratos de erro/fila. Regressão completa e CI são registrados no PR; as métricas acima pertencem à execução local especificada. Nenhuma live Twitch real foi acessada. Reconhecimento de Just Volleyball continua sem homologação por ausência de amostras reais autorizadas.


## H06.4 — preservação temporária da referência (em revisão)

A referência de placar é preservada por até 3 segundos de PTS desde a última leitura válida dos dois lados. O limite inclui a animação real observada de aproximadamente 2,33 s sem leitura (grade de 3 FPS; 46 de 55 intervalos OCR observados foram de até 2,5 s), com margem limitada. Ele não prova que toda ocultação curta seja uma animação: transições de tela ou de partida também podem acontecer nesse intervalo. Após 3 s, ou na mudança de transmissão, época, grupo ou lacuna de frames superior a 3 s, a referência é esquecida. Leituras de retorno ainda exigem a confirmação configurada; somente incrementos plausíveis ou reset confirmados geram SCORE_CHANGED. Uma perda longa não inventa eventos. O timestamp do evento continua sendo o da primeira leitura posteriormente confirmada, não o momento real da jogada. Não há POINT_SCORED nem automação.

O limite foi escolhido para esta amostra e pode não cobrir outras durações. Leituras parcialmente válidas, falhas intermitentes ou valores implausíveis podem impedir eventos: qualquer leitura inválida reinicia a sequência de confirmação, e uma mudança implausível não atualiza a referência existente. O teste offline compara versões usando as mesmas leituras de OCR, sem filas ou captura ao vivo, em partidas distintas da mesma transmissão. Seus eventos não são gabarito e exigem revisão humana; não se apresenta precisão nem recall sem anotações verificadas. As mensagens fixas de retomada, expiração e mudança de contexto não incluem placar, identidade, timestamps ou caminhos.

Comparação exploratória H06.4, usando duas janelas de 300 s e uma de 40 s para calibração: com as mesmas leituras OCR, a versão anterior emitiu 0 eventos nas janelas de avaliação e a nova 34 (16 e 18); a calibração passou de 0 para 2. A janela de menu de 30 s produziu 0 nas duas versões. Estes totais não identificam acertos ou falsos positivos; a revisão humana continua pendente. A avaliação offline não cobre o agendamento, as filas ou o comportamento ao vivo. Não houve evento RESET nos trechos reais analisados.

## 08.1 — score experimental e revisão após renderização

O protótipo offline usa as faixas acima e o contrato SCORE_CHANGED sem inferir ponto,
ataque ou vitória. O export histórico não tem confiança/estabilidade; faltantes recebem
zero bônus, e top-N abaixo de 60 exige opt-in. Os clipes são produzidos para revisão
posterior em biblioteca HTML isolada. Pesos, agrupamento, limites e protocolo humano em
[MISSION_08_1.md](MISSION_08_1.md). Esse experimento não altera o estado de homologação H06.4.
