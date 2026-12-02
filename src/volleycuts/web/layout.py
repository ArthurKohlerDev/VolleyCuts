"""Shared shell around the existing, independently maintained controls."""


def render_layout(auth: str, monitor: str, clips: str, capture: str, vision: str) -> str:
    def fragment(value: str) -> str:
        return value.replace("</html>", "")

    auth_content = fragment(auth).split("<h1>", 1)[1]
    auth_content = "<h2>" + auth_content.replace("</h1>", "</h2>", 1)
    monitor_content = fragment(monitor)
    monitor_content = monitor_content.replace('<h3>Histórico</h3><ul id="sessions"></ul>', "")
    # Scripts retain their existing IDs and event handlers, including the history list.
    history = '<h2>Histórico de transmissões</h2><ul id="sessions"></ul>'
    navigation = [
        ("dashboard", "Dashboard", "▦"),
        ("monitoramento", "Monitoramento", "◉"),
        ("biblioteca", "Biblioteca", "▤"),
        ("visao", "Reconhecimento visual", "◈"),
        ("historico", "Histórico", "◷"),
        ("configuracoes", "Configurações", "⚙"),
    ]
    links = "".join(
        f'<a href="#{key}" data-page="{key}"><span aria-hidden="true">{icon}</span>{label}</a>'
        for key, label, icon in navigation
    )
    panels = {
        "dashboard": '<h2>Visão geral</h2><p>Acompanhe a conexão, a transmissão e a captura no cabeçalho.</p><div class="welcome"><strong>Seu espaço de criação</strong><p>Configure sua conta e o monitoramento para começar. Os controles existentes estão disponíveis no menu.</p><a class="button-link" href="#monitoramento">Abrir monitoramento →</a></div>',
        "monitoramento": monitor_content + fragment(capture),
        "biblioteca": fragment(clips),
        "visao": fragment(vision),
        "historico": history,
        "configuracoes": auth_content,
    }
    sections = "".join(
        f'<section class="page" id="page-{name}" aria-labelledby="title-{name}" hidden><h1 class="page-title" id="title-{name}">{label}</h1><div class="card">{panels[name]}</div></section>'
        for name, label, _ in navigation
    )
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>VolleyCuts</title><link rel="stylesheet" href="/static/ui.css"></head><body>
    <a class="skip" href="#main">Ir para o conteúdo</a><aside class="sidebar"><div class="brand"><img src="/static/volleycuts-icon.png" alt=""><div><strong>VolleyCuts</strong><small>ESTÚDIO DE CLIPES</small></div></div><div class="nav-label">WORKSPACE</div><nav aria-label="Navegação principal">{links}</nav><div class="sidebar-foot">VolleyCuts <span id="side-version">—</span><br><small>Seu estúdio local</small></div></aside>
    <div class="shell"><header class="topbar"><div><span class="eyebrow">SEU WORKSPACE</span><div class="top-title">VolleyCuts <span>/</span> <span id="current-page">Dashboard</span></div></div><div class="status-row" aria-label="Estados dos serviços"><span class="status" id="header-auth">Twitch: carregando…</span><span class="status" id="header-live">Live: carregando…</span><span class="status" id="header-capture">Captura: carregando…</span><span class="version" id="header-version">v—</span></div></header><main id="main" tabindex="-1">{sections}</main></div><script src="/static/ui.js"></script></body></html>"""
