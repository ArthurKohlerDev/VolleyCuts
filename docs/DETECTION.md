# Detecção de destaques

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


## Motor visual 0.6.0 — implementação em validação

O módulo `vision` separa contratos e perfis, extração, pré-processamento, OCR, detectores temporais, diagnóstico e serviço. A extração usa FFprobe para selecionar índices de frames e seus PTS reais; FFmpeg decodifica apenas os índices escolhidos de um segmento reservado. A fila de segmentos tem duas vagas, a de frames começa com seis, e o atraso descarta os itens antigos sem bloquear a captura. A reserva é liberada depois do encerramento dos helpers de leitura. Um processo OCR persistente separado usa o mesmo supervisor de Job Objects, protocolo com limites, timeout e saídas sanitizadas. Tesseract/OpenCV ficam limitados a um thread nativo.

Os perfis aceitam até quatro regiões normalizadas, com tipo numérico ou máscara HSV, contraste, escala, limiarização, redução de ruído e inversão explícitos. O placar exige dois valores numéricos dentro dos limites, confiança mínima e confirmação em pelo menos dois frames (padrão três). A inicialização confirma uma referência sem emitir pontos. Incrementos plausíveis e reset para o valor configurado produzem SCORE_CHANGED com a primeira observação posteriormente confirmada; não significam automaticamente POINT_SCORED. Menus, OCR ausente, novo grupo/época/transmissão e lacunas longas reinicializam a referência. Marcadores de cor configurados produzem VISUAL_MARKER após confirmação temporal. Ataque, defesa, bloqueio, rally e vitórias não possuem detectores validados e não são emitidos.

A migração 8 guarda no SQLite somente configuração, perfis, progresso e eventos confirmados; não guarda os frames. O watermark evita reprocessamento após reinício, e IDs determinísticos deduplicam eventos. A retenção limita eventos a sete dias e cinco mil registros, perfis a dezesseis e prévias a uma imagem em memória com token de sessenta segundos. A API não aceita caminhos de imagens do navegador.

### Dependências e licenças

Versões selecionadas por metadados oficiais para Python 3.12/Windows x64: [OpenCV headless 5.1.0.95](https://pypi.org/project/opencv-python-headless/5.1.0.95/) (OpenCV Apache-2.0, empacotamento MIT e licenças das bibliotecas incluídas), [NumPy 2.5.5](https://pypi.org/project/numpy/2.5.5/) (BSD-3-Clause e licenças permissivas dos componentes incluídos), [tesserocr 2.13.0](https://pypi.org/project/tesserocr/2.13.0/) (MIT, com Tesseract Apache-2.0 e bibliotecas do wheel). A documentação oficial do tesserocr confirma que seus wheels Windows x64 incluem Tesseract/Leptonica; não se usa serviço OCR externo. O modelo inglês `tessdata_fast` vem do commit `65727574dfcd264acbb0c3e07860e4e9e9b22185`, SHA-256 `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`, licença Apache-2.0. Consultar os avisos das dependências antes de redistribuir os binários; o repositório não os incorpora.

A instalação padrão do modelo é `share/tessdata` dentro do ambiente Python. É possível indicar outro diretório local pelo ambiente `VOLLEYCUTS_TESSDATA_DIR`; essa opção não existe na API do navegador. O aplicativo inicia com a visão desativada mesmo sem essas dependências. A inicialização do OCR verifica também o carregamento real do engine, além da presença do pacote/modelo.

### Calibração futura com transmissão própria

Somente em computador pessoal e com fonte autorizada: habilitar a captura existente, aguardar segmentos validados e obter um frame pelo painel. Selecionar o perfil Just Volleyball, desenhar as regiões do placar e ajustar os limites/pré-processamento no JSON. Testar, comparar a região original e processada e conferir os valores/confianças. Salvar configurações como USER_CONFIGURED e iniciar a análise. Repetir em menus, placar estável, reset, pontos, diferentes resoluções e contrastes. Anotar os eventos esperados antes de comparar resultados. O estado USER_CONFIGURED registra configuração e não homologação do jogo. Nenhuma amostra real autorizada foi fornecida nesta missão; o perfil real continua não validado.

### Continuidade

O checkout de trabalho mantém HEAD antigo porque `.git` é somente leitura. A base confirmada é `efcdb68824b31207110e1c53eea16e2ede1e9212`; os arquivos correspondiam à árvore remota antes da Missão 06. O desenvolvimento é publicado na branch `mission/06-visual-detection`, criada dessa base. Em outro computador, usar clone novo e selecionar essa branch; conferir o commit indicado no PR. Não copiar bancos, credenciais, logs, modelos temporários ou mídia deste ambiente. `Desing/` permanece fora desta missão.
