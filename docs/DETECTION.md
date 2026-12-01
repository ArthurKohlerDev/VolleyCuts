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
