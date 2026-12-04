# Missão 09.6 — destino dos clipes locais no HD

Situação: implementação experimental em revisão, sem merge, homologação ou integração.
Pacote 0.6.0. Base: mission/09.5-intelligent-highlights, PR #14,
`ac20d5b0dc1572e0c6e31ad42067a190cf5a40f0`. Branch/worktree isolados da 09.6.
Nenhuma atualização da instalação em uso, acesso à Twitch real, mudança de credenciais
ou uso de banco/vídeos privados nos testes.

## Uso pelo painel

1. Abra **Meu bot → Armazenamento**, com a fila local vazia.
2. Clique **Escolher pasta no Windows**, escolha uma pasta local e confirme no diálogo.
   A escolha apenas preenche o campo; clique **Salvar destino** para validar e persistir.
   Também pode digitar um caminho absoluto, como `D:\VolleyCuts\Clipes`, no próprio painel.
   Não há PowerShell ou edição de JSON na operação normal.
3. O painel mostra a pasta, a subpasta de MP4s, espaço livre, uso e limite. Os MP4s ficam
   em `pasta-escolhida\originals`; `temp` contém somente temporários gerenciados do render.
   A pasta é criada se necessário. Buffer circular continua em seu destino independente.
4. Em **Limites do armazenamento local**, ajuste o orçamento da pasta (padrão 5 GiB) e a
   reserva livre no HD (padrão 256 MiB). Esses valores não alteram clipes oficiais Twitch.
5. Depois, use **INICIAR BOT** como antes. Os novos clipes automáticos durante a live
   usam esse destino. A mesma preferência vale para cortes locais manuais do serviço.
6. Os clipes anteriores continuam na Biblioteca, com caminhos, revisão e download
   originais. Nenhum MP4 é movido, apagado ou copiado para a pasta nova.
7. Para mudar o destino entre transmissões, aguarde também a fila finalizar: pausa/fim
   da captura não significa que todos os cortes enviados já terminaram. Os controles
   de alteração ficam bloqueados enquanto há jobs locais ativos.

A configuração fica no SQLite e é reaplicada após reinício. O bot continua desligado por
padrão. A migração mantém o destino padrão legado quando nenhuma preferência foi escolhida;
isso não é fallback de um destino indisponível. Uma pasta escolhida nunca é substituída
silenciosamente pelo padrão, pelo disco do aplicativo ou pela pasta dos clipes oficiais.
Não há gravação integral da live nem publicação externa nesta missão.

## Validação e falhas de armazenamento

Aceitos caminhos absolutos de unidades locais graváveis (fixas, removíveis e RAM disk).
Recusados raiz da unidade, UNC/rede, dispositivos especiais, nomes reservados, ADS,
travessias, symlinks/junctions/reparse points e sobreposição com buffers atuais/registrados.
Comparação com o buffer inclui caminho canônico, sem trocar o caminho persistido do destino.

Ao salvar, são validados volume, estrutura, capacidade e gravação real de uma pequena
sonda exclusiva em originals/temp, removida pelo próprio handle. Consultas periódicas
não criam pastas nem escrevem sondas. Preferência só muda depois da validação e de uma
segunda verificação transacional de jobs ativos. Falha preserva a preferência anterior.

São guardados limite, reserva livre e identificação do volume junto ao destino do job.
Uma troca normal de HD mantendo a letra é recusada quando o identificador difere. Isso
não constitui autenticação criptográfica do disco; identificadores clonados ou aliases
remapeados dentro do mesmo volume exigem cuidado operacional.

Cada envio verifica novamente o destino antes de reservar mídia. Antes de renderizar,
reconfere volume, uso da pasta e espaço livre. O limite de saída considera o menor entre
512 MiB por corte, orçamento restante e espaço livre menos a reserva. Exige margem de
64 MiB para iniciar. Não se enche o disco artificialmente para testar essa proteção.
Uso da pasta soma os arquivos nos diretórios gerenciados; não há limpeza automática de
MP4s para abrir espaço. Disputa de espaço com outros programas ainda pode provocar erro
real de I/O durante o render; esse resultado não autoriza redirecionamento.

HD ausente, trocado, sem espaço ou sem escrita produz orientação em português. Captura e
MP4s prontos permanecem independentes; cortes novos podem falhar até resolver o destino.
Uma falha após a reserva de envio ainda pode consumir vaga conservadoramente, conforme
a política existente da automação; não foi alterada a contagem da 09.4/09.5.

A Biblioteca verifica a identidade do volume para downloads de clipes locais novos.
Se o disco não está disponível/correto, informa a falha sem procurar o vídeo em outro
local. Clipes legados sem identidade registrada conservam seu caminho anterior.

## Jobs, concorrência e recuperação

A migração aditiva **13** cria local_clip_storage_config e acrescenta identificação do
volume/reserva livre aos jobs. Não consulta/copia credenciais ou arquivos de outro banco.
Os caminhos e limites dos clipes já estavam persistidos na tabela clips; o problema era
que o renderer e a recuperação ignoravam esses caminhos e usavam uma raiz global.
O orçamento local também dependia da configuração oficial Twitch. Ambos foram separados.

RenderJobRepository retorna snapshots por join com o clipe, e captura o destino no mesmo
BEGIN IMMEDIATE que insere job e Biblioteca. Um lock do serviço serializa validação/envio
com alteração; SQLite arbitra também a corrida com outros escritores. Se uma preferência
mudou depois da validação, o envio é recusado e libera a nova reserva de mídia. Nunca
redireciona o job para um destino que não foi validado para aquela operação.

Toda renderização, publicação e recuperação usa o snapshot do próprio job, incluindo
originals/temp na mesma unidade para publicação atômica. Repetir chave idempotente retorna
o job original e seu destino, mesmo que a preferência corrente seja outra. A configuração
oficial Twitch e os caminhos históricos não são reescritos.

Jobs RENDERING interrompidos falham como antes, liberando leases. Para VALIDATING com HD
indisponível, o registro é preservado e verificado novamente a cada 10 s; ao retornar o
volume correto, um arquivo publicado e validado pode ser adotado sem renderizar outra vez.
Ainda não há replay de render interrompido. A recuperação não apaga MP4s publicados; ela
pode remover somente temporários .part próprios, mantendo temporários oficiais separados.
Enquanto uma validação depende do HD ausente, a alteração do destino fica bloqueada:
reconecte a unidade para resolver a recuperação. Não há operação destrutiva de abandono.

## Seletor Windows

Um helper Python independente chama o diálogo clássico nativo SHBrowseForFolderW,
inicializa COM em seu próprio processo, libera o PIDL/COM e retorna somente o caminho ou
cancelamento. Não depende de Tk nem adiciona pacote. O processo é supervisionado por
ProcessTree, com saída de até 8 KiB e prazo de 120 s. Há uma seleção por vez. Erro/timeout
encerra o helper e oferece o campo de caminho; não altera a preferência. Cancelar também
não salva. A janela é local ao computador que executa o VolleyCuts, em sessão interativa.

A tentativa inicial via Tk não abriu janela utilizável neste ambiente e foi substituída.
O diálogo Win32 final foi efetivamente aberto, inspecionado e usado para escolher uma
pasta temporária; a resposta confirmou o caminho correto. Um erro inicial de conversão
do buffer LPWSTR foi corrigido e recebeu teste de interoperabilidade/cancelamento Unicode.
Referências: [SHBrowseForFolderW](https://learn.microsoft.com/en-us/windows/win32/api/shlobj_core/nf-shlobj_core-shbrowseforfolderw)
e [BROWSEINFOW](https://learn.microsoft.com/en-us/windows/win32/api/shlobj_core/ns-shlobj_core-browseinfow).

## Evidências e limites da validação

Ambiente Python 3.12 isolado no worktree, usando somente software/modelo já fixados da
09.5. Sem instalar dependências novas. Imports, FFmpeg/FFprobe e OCR usam o ambiente de
teste. Bancos, logs e vídeos sintéticos ficam fora do Git, em diretórios temporários.

Casos automatizados: caminhos inválidos/rede/dispositivo, separação do buffer, gravação
nativa de sonda, preferência independente da Twitch, persistência após novo app, jobs
antigos/novos/idempotência, fila ativa e corrida transacional, falta/troca de volume,
limites/espaço e permissões simulados, adoção pós-falha sem apagar MP4, Biblioteca sem HD,
segurança loopback/Origin, UI DOM, cancelamento/timeout e protocolo Unicode do seletor.

O Windows expôs somente C: como unidade de dados nesta execução. Para validar outra
letra, o teste criou um mapeamento SUBST temporário de Z: para uma pasta exclusiva do
próprio teste, após confirmar que a letra estava livre. Remove somente esse mapeamento
se ainda corresponde ao teste; não apaga arquivos nem altera discos/partições.
**Não é outro HD físico**, teste de vazão USB nem evidência de desconexão física.

No integrado nativo dessa unidade lógica: captura no C:, OCR/atividade/score e MP4
automático de 30 s em Z:, sem arquivo correspondente no destino padrão. Depois da fila
ficar vazia, alterou a preferência para outro diretório no C: e gerou outro MP4 de 5 s
pelo mesmo serviço. A Biblioteca serviu os dois arquivos de suas raízes distintas e
preservou revisão; o hash do primeiro permaneceu igual, com captura ainda CAPTURING.
Esse segundo pedido era local manual, para verificar roteamento de destino. O primeiro
foi realmente enviado pela automação experimental, não um arquivo sentinela.

Referência executada: **74,77 s pytest**, MP4 automático H.264/AAC de **539.878 bytes**,
duração 30,0 s; **188 frames** contabilizados no exercício de 72,72 s. O integrado da
09.5 também é executado no destino padrão para regressão. Esses números não são teste
de desempenho de HD externo. Espaço cheio, ACL insuficiente e ausência/troca de volume
foram simulados; não foram alteradas ACLs reais ou preenchido/desconectado disco real.

Interface conferida na porta isolada 8096: pasta/espaço exibidos, caminho selecionado,
salvo e mantido após reload, com bot e captura desligados. Campo de pasta ocupa a largura
do painel e caminhos longos quebram linha. Servidor de prévia encerrado.

## Homologação manual pendente

1. Revisar o PR e preparar uma instalação de teste separada, com backup e a instância
   anterior encerrada pelo operador antes de migrar seu banco. Esta missão não a migrou.
2. Em HD físico disponível, escolher uma pasta nova de testes pelo painel e salvar.
   Conferir unidade, espaço, limites, reinício e nenhuma mudança de credenciais.
3. Com fonte própria autorizada, verificar cortes durante captura e seus MP4s na pasta
   escolhida/Biblioteca. Conferir que o buffer continua em outro destino.
4. Esperar a fila concluir, trocar de destino entre sessões e conferir downloads/revisão
   de clipes antigos e novos. Não mover os vídeos manualmente durante o teste.
5. Em ambiente controlado, observar unidade ausente, proteção de escrita e quota; restaurar
   o HD correto e verificar recuperação de VALIDATING, sem fallback nem exclusão de MP4s.

HD físico separado e desconexão física continuam pendentes por indisponibilidade neste
ambiente. Homologação Twitch/OCR/esportiva, distribuição completa e endurance de várias
horas permanecem fora desta missão. Nenhum merge ou alteração dos PRs anteriores.


## Comandos de validação

Com Python 3.12 do ambiente isolado, PATH incluindo `.venv/Scripts`,
VOLLEYCUTS_TEST_FFMPEG_DIR nessa pasta, VOLLEYCUTS_TESSDATA_DIR em `.venv/share/tessdata`,
PYTHONUTF8 e PYTHONDONTWRITEBYTECODE habilitados:

```text
.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --junitxml=.tmp/mission-09.6/regression-final.xml tests/unit tests/integration/test_score_automation.py tests/integration/test_live_highlights.py tests/integration/test_monitor.py tests/integration/test_clips.py tests/integration/test_vision_http.py tests/integration/test_vision_ocr.py tests/integration/test_capture_http.py tests/integration/test_capture_rendering.py
.venv\Scripts\python.exe -B -m pytest -q -s -p no:cacheprovider --junitxml=.tmp/mission-09.6/native-storage.xml tests/integration/test_live_highlights.py -k another-drive-letter
.venv\Scripts\python.exe -B -m ruff format --check .
.venv\Scripts\python.exe -B -m ruff check --no-cache .
.venv\Scripts\python.exe -B scripts/check_javascript.py
.venv\Scripts\python.exe -B -m pip check
```

Regressão local selecionada: **365 testes aprovados, nenhuma falha, em 300,19 s**. O lote inclui
os destinos padrão e alternativo com captura, OCR, automação e FFmpeg nativos.
Ruff format conferiu **129 arquivos** após os testes adicionais de métricas, Ruff check passou, **11 blocos/scripts JavaScript**
foram validados e pip check não encontrou dependências incompatíveis. git diff --check
também passou. A base 09.5 permanece limpa, e a alteração preexistente em
docs/HOMOLOGATION.md do repositório original foi preservada.

O ensaio nativo específico passou com um caso selecionado e um deselecionado; o lote final
inclui ambos. Repetições de testes focados/nativos não são somadas ao total distinto.
Um aviso preexistente de depreciação Starlette/AnyIO permanece. Testes da versão da
migração e fakes do renderer foram atualizados ao novo snapshot/diagnóstico; as primeiras
falhas de sonda e conversão Win32 foram corrigidas e cobertas. Não se contam tentativas
falhas como aprovadas. Soak de várias horas não foi executado.

### Diagnóstico das primeiras execuções da CI

No commit 33b3860, a CI completa coletou 470 casos. Na execução de PR, houve
468 aprovados, um pulado e uma falha em 996,19 s: o medidor do teste de dez minutos
enumerava um segmento e chamava stat depois de a retenção circular já removê-lo.
Na execução de push, houve 468 aprovados, um pulado e outra falha em 1.403,03 s:
o coletor de métricas encontrou um runner ainda sem ProcessTree. Os dois MP4s e seus
downloads/revisão já haviam passado nesse teste; a falha ocorreu na coleta/teardown.

Foram corrigidas somente as medições dos testes: lstat único por segmento, ignorando
apenas FileNotFoundError esperado da retenção (sem esconder PermissionError), e skip
da árvore ainda ausente, continuando a medir processos existentes. O teardown do teste
nativo agora fecha seus serviços mesmo se o sampler falhar. Três casos determinísticos
de regressão passaram em 3,05 s. As verificações e limites de produto não foram afrouxados.
O teste nativo de dez minutos e a nova CI completa são repetidos após essa correção.
