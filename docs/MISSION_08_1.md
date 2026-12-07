# Missão 08.1 — score e primeiros clipes automáticos (experimental)

Status: em revisão. Aplicação permanece 0.6.0; protótipo offline 08.1 opt-in.
Referência do detector: H06.4, commit `4b1e5529451533724c3a26e1bed07bb75bbca124`,
PR #9 ainda em rascunho. A branch parte dessa referência para consumir seus contratos;
o PR deve ter `fix/h06-temporal-baseline` como base, expondo somente a mudança 08.1.
Não constitui homologação do detector nem habilita automação durante captura.

## Fluxo implementado

`scoring.engine` recebe `ScoreSignal` ou adapta o contrato `VisualEvent` existente por
`ScoreSignal.from_event`. Aceita somente SCORE_CHANGED de vision.score, preserva
identidade/contexto e confiança OCR. Não interpreta SCORE_CHANGED como POINT_SCORED.
`scoring.offline` importa o export histórico H06.4, classifica, agrupa, seleciona e
coordena o renderizador independente `clips.vod`. Não usa SQLite, rede ou credenciais.
Os resultados são apresentados em biblioteca HTML local, CSV e JSON próprios; não há
integração nesta missão com os registros da Biblioteca do aplicativo.

O export histórico contém horários de primeira leitura/confirmação, placares, tipo e
alertas, mas não contém confiança OCR nem estabilidade. O adaptador verifica a evidência
de confirmação correspondente à grade de 3 FPS; esses tempos são aproximados de VOD,
não PTS de frames auditados nem o momento exato do ponto. Nunca usa colunas humanas como
verdade nem como sinal de ranking. A origem e o SHA-256 do export ficam no índice local.
A procedência do export é operacional: o CSV não possui assinatura do detector; confira
sua origem e o commit antes da execução. A confiança aceita pelo contrato é a medida
fornecida pelo OCR, sem interpretação como probabilidade calibrada.

## Pontuação explicável v1

Pesos configuráveis via `Weights`, calculados deterministicamente:

| Evidência | Contribuição |
|---|---:|
| Mudança confirmada temporalmente | +30 |
| Incremento plausível de uma unidade em um lado | +10 |
| Confiança OCR disponível | até +20 × confiança |
| Estabilidade observada antes, saturada em 2 s | até +10 |
| Estabilidade observada depois, saturada em 2 s | até +10 |
| Alerta de falha de leitura | −15 |
| Outro evento a menos de 5 s no mesmo contexto | −10 |
| Reset confirmado para 0–0 | −25 |
| Mudança incompatível com incremento unitário/reset | −15 |

Sinais ausentes não recebem bônus. Reset não recebe o bônus de incremento. O score é
limitado a 0–100; os sinais visuais atuais alcançam no máximo 80 com os pesos padrão.
Não se adicionam pesos de ataque, bloqueio, defesa, vitória, áudio ou chat sem evidência.
As faixas são as de DETECTION.md: 0–39 ignorar, 40–59 regular, 60–79 bom, 80–94 excelente,
95–100 destaque. São faixas de ranking experimental, sem comprovação de relevância
esportiva. O export H06.4 tem máximo 40 com os dados disponíveis.

Eventos repetidos por ID ou por contexto/tempo/transição são deduplicados. ID conflitante
é recusado. Agrupamento exige mesmo contexto, intervalo entre eventos de até 15 s e
extensão total de até 25 s (evita encadeamento ilimitado). A nota é a do melhor suporte
do grupo, sem somar evidência correlacionada; alertas e proximidade de outros membros
são propagados ao grupo quando ainda não penalizados. O JSON preserva todos os membros.

Ordenação: score decrescente, início e ID para desempate. Janelas com qualquer sobreposição
são suprimidas após o ranking. No máximo 10 resultados por execução, uma renderização
simultânea. Por padrão exige score 60; `--experimental-top` permite selecionar abaixo
esse limiar explicitamente. Todos os resultados deste experimento são marcados como
experimentais, inclusive se futuramente atingirem 60. A política pode suprimir momentos
distintos próximos; não garante recall e não usa top-N como prova de qualidade.

## Janela, mídia e recursos

Alvo 30 s: 25 s antes e 5 s depois do último evento do grupo, ajustados às bordas da
mídia. Todos os membros ficam incluídos. Em mídia menor que 30 s usa sua duração total.
Os eventos são filtrados pelos intervalos autorizados; o contexto do clipe pode começar
antes do intervalo. Não se extrai nem se analisa a gravação inteira.

FFmpeg recodifica em H.264/AAC, preserva resolução e áudio e remove metadados/chapters.
Origem deve ser MP4 local com vídeo/áudio e origem temporal próxima de zero; outras
origens são recusadas para evitar mapeamento silencioso de tempos. Reutiliza ProcessTree
(Job Object no Windows) e a validação estrutural MP4 existente. Subprocessos têm timeout,
argumentos explícitos e diagnósticos sanitizados; protocolos limitados a file/pipe.
Renderização tem até 180 s, decode até 60 s, probe até 20 s e saída capturada até 1 MiB.
Saída por clipe limitada a 512 MiB, dois threads de codificação e reserva de espaço livre.
Cada MP4 exige probe, H.264/AAC, duração dentro de 0,25 s, início A/V dentro de 0,1 s,
durações das pistas dentro de 0,25 s e decodificação completa das duas pistas sem erro.
Publicação por link atômico sem sobrescrita e remoção do temporário após validação.
Tamanho/mtime da fonte são conferidos por renderização; o original nunca é aberto para
escrita. A saída deve ser diretório novo fora de qualquer checkout Git.

A execução tem quantidade limitada e um diretório novo por lote; não fornece retomada de
jobs, retenção automática, cache entre lotes, fila persistente ou tolerância a mídia remota.
O índice registra falhas individuais e o processo retorna erro se o lote ficar incompleto.

## Execução local

Usar Python 3.12 e dependências/FFmpeg já existentes; não executar instaladores. Definir
PYTHONPATH para `src` do worktree 08.1 (não reinstalar o pacote editável do checkout
original). Conferir `import volleycuts; print(volleycuts.__file__)` antes de rodar:

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
& $python -m volleycuts.scoring.offline `
  --media $mp4Autorizado --events $csvH064 --tools $diretorioFfmpeg `
  --output $diretorioNovoForaDoGit --experimental-top --limit 10
```

Default: 5280–5580 s e 8880–9180 s. Outros intervalos explícitos: `--interval INICIO FIM`
(em segundos; pode repetir). Saída `biblioteca.html` abre no Edge/Chrome sem servidor,
com players dos MP4 locais ordenados por score; `index.csv` contém resumo e justificativa;
`index.json` contém candidatos, eventos agrupados, pesos, validação e estado por arquivo.
Não incluir esses dados, MP4s, imagens ou caminhos privados no Git.

## Homologação posterior

Reproduzir os MP4s, conferir placares/transições contra o original e avaliar contexto,
áudio, sincronismo e interesse do momento. Aprovar/rejeitar os cortes após a produção.
Registrar omissões e redundâncias. Metas de qualidade, precisão e recall só poderão ser
calculadas após anotação humana independente e revisão dos períodos sem candidatos.
Os dois intervalos são partidas da mesma sessão, não validação entre sessões.
Sem aprovação humana, manter 08.1 experimental e os PRs #7, #8 e #9 inalterados.

## Verificações

Testes determinísticos cobrem pesos, faixas, desconhecidos, resets, alertas em grupos,
identidade/contexto, replays, agrupamento limitado, ranking, sobreposição, bordas e
mídia curta. Integração gera somente mídia sintética: exporta 30 s no início/meio/fim,
valida decode A/V, conteúdo do marcador no instante esperado, áudio não vazio e
preservação da fonte/saída; fonte sem áudio é recusada. A regressão e o lote real têm
seus resultados registrados na seção de execução abaixo após conclusão.

## Execução exploratória de 2026-12-03

VOD autorizada: 21.297,075 s (~5 h 54 min 57 s), 1280×720, ~60 FPS médios,
H.264/AAC. Somente eventos de 01:28–01:33 e 02:28–02:33 foram usados.
34 eventos importados, 0 repetições exatas no export, 16 grupos: 14 com score 40,
um com score 25 e um com score 15 (alertas preservados). Ranking conservador e supressão
de sobreposição selecionaram dez grupos com score 40/100, faixa regular, experimentais.
Empates foram decididos por início/ID; não são dez melhores jogadas homologadas.

Todos os dez arquivos: 30,000 s, 1280×720, H.264/AAC, validação estrutural e decode
completo de vídeo/áudio aprovados. Total de 207.282.294 bytes (~197,7 MiB). Nenhuma
janela selecionada se sobrepõe; nenhum temporário incompleto permaneceu. Tamanho e
mtime da fonte permaneceram iguais. Evidências privadas detalhadas, nomes dos MP4s,
placares e horários constam somente nos índices do diretório local isolado.

São vários eventos agrupados por clipe em parte do lote: o placar inicial/final no
resumo é agregado, e o JSON registra cada transição individual. As janelas de contexto
podem atravessar o começo dos intervalos de avaliação. Nenhuma precisão/recall ou
qualidade esportiva foi declarada; revisão posterior dos MP4s continua necessária.

Verificações novas: `python -m pytest tests/unit/test_scoring.py
 tests/integration/test_vod_rendering.py -q` — 29 aprovados (4,06 s na execução final).
`python -m ruff check .`, `python -m ruff format --check .` (100 arquivos),
`python scripts/check_javascript.py` (8 blocos) e `python -m pip check`: aprovados.
A checagem inicial de formatação apontou um arquivo e foi corrigida antes da entrega.
Os testes do marcador/áudio expuseram um literal de duração inválido no roteiro do
próprio teste; corrigido e reexecutado com 29/29 aprovados. Regressão completa abaixo.

Regressão completa: `python -m pytest --basetemp <temporario-isolado> -q --junitxml
 <temporario-isolado>/junit.xml` — **359 aprovados**, 0 falhas, 1 aviso existente de
Starlette/AnyIO, em 793,28 s (13 min 13 s), com FFmpeg e OCR reais sobre fixtures sintéticas.
A suíte começou antes dos ajustes finais de apresentação e da recusa adicional de ID
conflitante em replay; os **29 testes do protótipo foram repetidos após esses ajustes**
e passaram em 4,33 s, incluindo o novo teste de índices/horários. O ranking final foi
recalculado e comparado com os IDs dos dez clipes publicados: correspondência exata.
Não houve instalação/atualização de dependências nem alteração de outros worktrees.

**Situação: 08.1 experimental, em revisão; revisão humana dos clipes e merge pendentes.**
