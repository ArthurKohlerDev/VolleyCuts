# Library UI fragment with the existing local and official clip actions.

CLIPS_UI = """<div class="clip-library" id="clip-library">
  <header class="clip-heading">
    <p class="clip-eyebrow">WORKSPACE / CORTES</p>
    <h2 class="clip-heading-title">Biblioteca de cortes</h2>
    <p class="clip-heading-copy">Revise os momentos detectados e selecione o que merece ser exportado.</p>
    <p id="clip-count" class="clip-count" aria-live="polite">Carregando biblioteca…</p>
    <div class="clip-summary" role="group" aria-label="Contagens dos até 200 registros recentes retornados pela API; os números não são totais históricos">
      <span class="clip-stat"><strong id="clip-loaded-count">—</strong><span>carregados</span></span>
      <span class="clip-stat"><strong id="clip-pending-count">—</strong><span>aguardando revisão</span></span>
      <span class="clip-stat"><strong id="clip-approved-count">—</strong><span>aprovados</span></span>
      <span class="clip-stat"><strong id="clip-rejected-count">—</strong><span>rejeitados</span></span>
    </div>
    <div class="clip-view-toggle" role="group" aria-label="Modo de visualização">
      <button type="button" id="clip-view-grid" data-view="grid" aria-pressed="true">▦ Grade</button>
      <button type="button" id="clip-view-list" data-view="list" aria-pressed="false">☷ Lista</button>
    </div>
  </header>
  <form class="clip-filters" id="clip-filters" aria-label="Filtros da biblioteca">
    <label class="clip-filter clip-filter-search"><span class="clip-sr-only">Buscar título</span>
      <input id="clip-search" name="search" type="search" maxlength="140" autocomplete="off" placeholder="Buscar título">
    </label>
    <label class="clip-filter"><span class="clip-sr-only">Origem</span>
      <select id="clip-source" name="source" aria-label="Origem"><option value="">Origem: todas</option><option value="LOCAL_CAPTURE">Corte local</option><option value="VOD_TWITCH">VOD Twitch</option><option value="VOD_LOCAL">VOD local autorizada</option><option value="TWITCH_OFFICIAL">Oficial Twitch</option></select>
    </label>
    <label class="clip-filter"><span class="clip-sr-only">Processamento</span>
      <select id="clip-state" name="state" aria-label="Processamento"><option value="">Processamento: todos</option></select>
    </label>
    <label class="clip-filter"><span class="clip-sr-only">Revisão</span>
      <select id="clip-review" name="review" aria-label="Revisão"><option value="">Revisão: todas</option><option value="PENDING_REVIEW">Aguardando revisão</option><option value="APPROVED">Aprovado</option><option value="REJECTED">Rejeitado</option></select>
    </label>
    <label class="clip-filter"><span class="clip-sr-only">Ordenar</span>
      <select id="clip-sort" name="sort" aria-label="Ordenar"><option value="newest">Ordenar: mais recentes</option><option value="oldest">Mais antigos</option><option value="duration-desc">Maior duração</option><option value="duration-asc">Menor duração</option></select>
    </label>
    <button class="clip-clear" id="clip-clear" type="button">Limpar filtros</button>
    <label class="clip-filter"><span class="clip-sr-only">Partida ou intervalo</span><select id="clip-match" aria-label="Partida ou intervalo"><option value="">Partidas e intervalos</option></select></label>
    <details class="clip-advanced-filters" id="clip-advanced">
      <summary>Mais filtros</summary>
      <div class="clip-advanced-fields">
        <label>Sessão
          <select id="clip-session" name="session"><option value="">Todas</option></select>
        </label>
        <label>Data inicial
          <input id="clip-date-from" name="date-from" type="date">
        </label>
        <label>Data final
          <input id="clip-date-to" name="date-to" type="date">
        </label>
        <label>Duração mínima (s)
          <input id="clip-duration-min" name="duration-min" type="number" min="0" step="0.1" inputmode="decimal">
        </label>
        <label>Duração máxima (s)
          <input id="clip-duration-max" name="duration-max" type="number" min="0" step="0.1" inputmode="decimal">
        </label>
      </div>
    </details>
  </form>
  <p class="clip-alert" id="clip-alert" role="status" aria-live="polite" hidden></p>
  <p class="clip-action-message" id="clip-action-message" role="status" aria-live="polite" hidden></p>
  <div id="clip-items" class="clip-items clip-grid" aria-live="polite"></div>
  <section class="clip-detail" id="clip-detail" aria-labelledby="clip-detail-title" hidden>
    <header class="clip-detail-heading">
      <div><p id="clip-detail-source" class="clip-eyebrow"></p><h3 id="clip-detail-title"></h3><p id="clip-detail-meta" class="clip-detail-meta"></p><p id="clip-detail-evidence" class="clip-detail-meta"></p></div>
      <button type="button" id="clip-detail-close" class="clip-secondary">Fechar detalhes</button>
    </header>
    <p id="clip-detail-state" class="clip-detail-state"></p>
    <div class="clip-player-wrap" id="clip-player-wrap" hidden>
      <video id="clip-video" controls preload="none" playsinline aria-label="Reprodução do corte selecionado"></video>
      <p id="clip-player-message" class="clip-player-message" role="status"></p>
      <button type="button" id="clip-play" class="clip-primary">Reproduzir MP4</button>
    </div>
    <div class="clip-detail-actions" id="clip-detail-actions"></div>
  </section>
  <details class="clip-official" id="clip-official">
    <summary>Criação oficial na Twitch <span>Configuração e controles existentes · desativado por padrão</span></summary>
    <p class="clip-official-notice">Esta ação solicita a criação de um clipe oficial na Twitch. O resultado pode ser publicado no canal. O uso permanece sob confirmação explícita.</p>
    <button type="button" id="clip-permissions">Autorizar permissões de clipes</button>
    <p id="clip-scopes" class="clip-helper">Permissões: ainda não consultadas</p>
    <label><input type="checkbox" id="clip-enabled"> Ativar criação oficial</label>
    <label><input type="checkbox" id="clip-confirm"> Confirmo que o clipe pode ser publicado na Twitch</label>
    <div class="clip-official-fields">
      <label>Duração (5–60 s) <input type="number" id="clip-duration" min="5" max="60" step="0.1" value="30"></label>
      <label><input type="checkbox" id="clip-auto" checked> Baixar automaticamente</label>
      <label>Diretório de armazenamento <input id="clip-dir" maxlength="1000" autocomplete="off"></label>
      <label>Prazo da solicitação (1–30 s) <input type="number" id="clip-ttl" min="1" max="30" value="30"></label>
      <label>Limite de armazenamento (bytes) <input type="number" id="clip-limit" min="64" value="5368709120"></label>
    </div>
    <div class="clip-official-actions">
      <button type="button" id="clip-save" class="clip-secondary">Salvar configuração</button>
      <label>Título opcional <input id="clip-title" maxlength="140" autocomplete="off"></label>
      <button type="button" id="clip-create" disabled>Solicitar clipe oficial</button>
    </div>
    <p id="clip-status" class="clip-helper" role="status" aria-live="polite"></p>
  </details>
  <p class="clip-api-limit">A lista usa somente registros locais e exibe até 200 cortes recentes, conforme o limite da API.</p>
</div>"""
