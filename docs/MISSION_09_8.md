# Missão 09.8 — memória de avaliações e aprendizado local

Versão 0.6.0 experimental. **Em revisão; implementação isolada em worktree, sem merge,
homologação com clipes reais ou migração do banco em uso.** Branch
`mission/09.8-learning-memory`, criada a partir de `e761afe`. Nenhuma dependência nova.

## Escopo entregue

- Migração aditiva do SQLite para o schema 16 com `learning_examples`,
  `learning_example_revisions`, `learning_models`, `learning_state` e
  `rally_annotations`. Tabelas e registros anteriores, incluindo `highlight_reviews`,
  permanecem intactos.
- Um único exemplo por clipe. Corrigir decisão, nota, categorias, observação ou horário
  de jogada perdida atualiza esse exemplo e grava a revisão anterior no histórico, sem
  duplicar o clipe ou o exemplo.
- Aprovar/rejeitar continua em um clique e grava `clips.approval` como antes. A
  avaliação enriquecida é opcional e usa um endpoint separado.
- Sinais persistidos por exemplo: IDs de clipe/job/VOD, perfil OCR e snapshot, versão do
  classificador, pontuação original, sinais visuais/de áudio/contexto de placar, duração
  da atividade, confianças, decisão, nota, categorias, observações, horário de jogada
  perdida e datas.
- `feature_version=2` somente quando há sinais observados. Clipes antigos e avaliações
  LIVE ficam como legado (`feature_version=1`) e não entram no treino.
- Modelo adaptativo opcional, um reranqueador logístico em Python puro. O ajuste é
  limitado a −20…+20 pontos e é aplicado **somente em VOD**, antes do ranking global
  existente. O piso de 60 pontos, a eliminação de sobreposições e o limite de clipes
  continuam valendo.
- Validação leave-one-VOD-out com `precision@10`, `precision@20` e acurácia. O modelo só
  é recomendado quando não fica inferior ao baseline nas três medidas. Ativação manual
  exige essa recomendação e o mínimo de 8 aprovados, 8 rejeitados e 3 VODs diferentes.
- A versão ativa é congelada no início do job VOD. Treinar, ativar ou reverter durante
  uma análise VOD ou bot LIVE é bloqueado pela API.
- Página **Memória do bot** com contagens, prontidão, categorias, modelos, comparação e
  histórico recente. A Biblioteca ganhou nota 1–5, categorias, observação e horário de
  jogada perdida sem remover as ações de um clique.
- Anotação manual de jogada perdida fica em `rally_annotations` para um futuro detector
  de rallies. Nenhuma detecção semântica foi inventada nesta missão.

## Banco e contrato de segurança

O schema 16 é aditivo e idempotente, mas **não foi executado no banco
`vod-session`** nem em produção. A migração real exige backup e autorização após o fim
da análise VOD ativa. `initialize_database` preserva as tabelas e os valores anteriores;
os testes cobrem migração a partir de versões antigas e a preservação de
`highlight_reviews`.

A ausência de avaliação nunca vira rejeição. Confiança de OCR não é usada como qualidade
esportiva. Views/downloads não são usados como exemplo positivo. Nenhum MP4, clipe ou
histórico é apagado pela memória ou pela troca de modelo. Reverter restaura o baseline
sem remover o modelo treinado nem as avaliações.

O motor LIVE da 09.6 e a sessão LIVE não foram alterados. O caminho LIVE continua usando
`highlights-1`; se uma revisão LIVE for registrada, ela fica como legado e não treina o
modelo adaptativo de VOD.

## API local

- `GET /api/v1/learning/status`
- `POST /api/v1/learning/train`
- `POST /api/v1/learning/activate` (`model_id` opcional)
- `POST /api/v1/learning/revert`
- `POST /api/v1/learning/annotations`
- `POST /api/v1/clips/{id}/review` (decisão + nota/categorias/observação/jogada perdida)

As rotas usam o mesmo controle loopback, `Origin`, `Host`, `Content-Type` e
`Cache-Control: no-store` das demais rotas. Treino e ativação retornam `409` com
mensagem clara durante análise VOD ou bot LIVE.

## Testes executados

Ambiente: Python 3.12.10, `.venv` existente da 09.6 via `PYTHONPATH`, sem instalação de
dependências. Comandos:

```powershell
python -m ruff check src/volleycuts/learning src/volleycuts/web/clips.py `
  src/volleycuts/web/learning.py src/volleycuts/web/app.py `
  src/volleycuts/vod/service.py src/volleycuts/vod/repository.py `
  src/volleycuts/web/layout.py tests/unit/test_learning.py tests/unit/test_operations.py
python -m pytest tests/unit -q
python -m pytest tests/integration -q
```

Resultados reais:

- Ruff: todos os arquivos verificados sem avisos.
- Unitários: **385 aprovados**, 1 aviso de depreciação do Starlette.
- Integração: **168 aprovados, 24 ignorados**, 1 aviso de depreciação do Starlette.
- `tests/unit/test_learning.py` cobre schema 16 aditivo, correção sem duplicação,
  prontidão 8/8/3, sinais ausentes, treino/avaliação, ativação bloqueada, congelamento do
  modelo no job VOD, endpoints de revisão e ausência de avaliação como rejeição.
- `tests/unit/ui_clips.cjs` e `tests/unit/ui_learning.cjs` cobrem os controles sintéticos
  da Biblioteca e da página de memória em DOM restrito.

## Limitações e o que não foi validado

- A validação do modelo é exclusivamente sintética nesta entrega. **Não há evidência de
  melhoria esportiva em clipes reais.**
- O banco `vod-session` não foi migrado e nenhum clipe real foi avaliado nesta missão.
- A coleta de 8 aprovados, 8 rejeitados e 3 VODs distintos ainda precisa ser feita em uso
  autorizado.
- O modelo é interpretável e limitado, mas não detecta rallies, não entende regras de
  vôlei e não corrige placar.
- A decisão continua humana. O painel não afirma melhoria sem o resultado da comparação
  por VOD e marca amostras pequenas como inconclusivas.
- Não há publicação de modelo, telemetria externa, API paga ou dependência nova.

## Roteiro de homologação (após autorização)

1. Confirmar o fim da análise VOD ativa e parar o bot LIVE.
2. Fazer backup verificável do banco em uso e copiá-lo para uma instalação de teste.
3. Abrir a aplicação, confirmar schema 16 e que os clipes/avaliações anteriores continuam
   acessíveis.
4. Revisar clipes reais até atingir o mínimo de 8 aprovados, 8 rejeitados e 3 VODs com
   sinais da versão 2. Usar nota e categorias com moderação e consistência.
5. Treinar, revisar `precision@10`, `precision@20`, acurácia, amostra e notas de
   inconclusividade. Não ativar modelo inferior ou inconclusivo.
6. Ativar, iniciar uma VOD nova e confirmar que a versão ficou fixada no job, que a
   pontuação original, o ajuste e os motivos foram registrados e que o MP4 foi gerado.
7. Comparar os clipes da VOD com e sem o modelo, registrar viés e limitações e reverter
   ao baseline se não houver ganho claro. Reverter não apaga clipes nem avaliações.

## Situação

Commit `87ae43f` e **PR #17 em rascunho**. Sem merge, homologação real ou integração. A
próxima missão não deve começar automaticamente.
