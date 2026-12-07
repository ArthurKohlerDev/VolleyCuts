"""Shared shell around the existing, independently maintained controls."""

from pathlib import Path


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
        ("bot", "Meu bot", "pulse"),
        ("vod", "Analisar VOD", "library"),
        ("dashboard", "Dashboard", "grid"),
        ("monitoramento", "Monitoramento", "pulse"),
        ("automaticos", "Clipes automáticos", "pulse"),
        ("biblioteca", "Biblioteca", "library"),
        ("memoria", "Memória do bot", "pulse"),
        ("visao", "Reconhecimento visual", "eye"),
        ("historico", "Histórico", "clock"),
        ("configuracoes", "Configurações", "settings"),
    ]
    icons = {
        "grid": '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/>',
        "pulse": '<rect x="3" y="4" width="18" height="15" rx="2"/><path d="M6 12h3l2-4 2 7 2-3h3M8 22h8"/>',
        "library": '<rect x="3" y="5" width="18" height="15" rx="2"/><path d="M7 3v4M17 3v4M7 11h10M7 15h7"/>',
        "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
        "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
        "settings": '<circle cx="12" cy="12" r="3"/><circle cx="12" cy="12" r="8"/><path d="M12 1v3M12 20v3M1 12h3M20 12h3M4 4l2 2M18 18l2 2M20 4l-2 2M6 18l-2 2"/>',
    }
    links = "".join(
        f'<a href="#{key}" data-page="{key}"><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{icons[icon]}</svg>{label}</a>'
        for key, label, icon in navigation
    )
    first_end = links.index("</a>", links.index("</a>") + 4) + 4
    links = (
        links[:first_end]
        + '<details class="advanced-nav"><summary>Área avançada</summary>'
        + links[first_end:]
        + "</details>"
    )
    static = Path(__file__).parent / "static"
    dashboard = (static / "dashboard.html").read_text(encoding="utf-8")
    overview = (static / "monitor.html").read_text(encoding="utf-8")
    panels = {
        "bot": (static / "bot.html").read_text(encoding="utf-8"),
        "vod": (static / "vod.html").read_text(encoding="utf-8"),
        "dashboard": dashboard,
        "monitoramento": overview + monitor_content + fragment(capture),
        "biblioteca": fragment(clips),
        "memoria": (static / "learning.html").read_text(encoding="utf-8"),
        "automaticos": (static / "automation.html").read_text(encoding="utf-8"),
        "visao": fragment(vision),
        "historico": history,
        "configuracoes": auth_content,
    }
    sections = "".join(
        f'<section class="page" id="page-{name}" aria-labelledby="title-{name}" hidden><h1 class="page-title" id="title-{name}">{label}</h1><div class="card">{panels[name]}</div></section>'
        for name, label, _ in navigation
    )
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>VolleyCuts</title><link rel="stylesheet" href="/static/ui.css"><link rel="stylesheet" href="/static/operations.css"><link rel="stylesheet" href="/static/clips.css"><link rel="stylesheet" href="/static/automation.css"><link rel="stylesheet" href="/static/bot.css"><link rel="stylesheet" href="/static/learning.css"><script src="/static/coordinator.js"></script></head><body>
    <a class="skip" href="#main">Ir para o conteúdo</a><aside class="sidebar"><div class="brand"><img src="/static/volleycuts-icon.png" alt=""><div><strong>VolleyCuts</strong><small>ESTÚDIO DE CLIPES</small></div></div><div class="nav-label">WORKSPACE</div><nav aria-label="Navegação principal">{links}</nav><div class="sidebar-foot">VolleyCuts <span id="side-version">—</span><br><small>Seu estúdio local</small></div></aside>
    <div class="shell"><header class="topbar"><div><span class="eyebrow">SEU WORKSPACE</span><div class="top-title">VolleyCuts <span>/</span> <span id="current-page">Dashboard</span></div></div><div class="status-row" aria-label="Estados dos serviços"><span class="status" id="header-auth">Twitch: carregando…</span><span class="status" id="header-live">Live: carregando…</span><span class="status" id="header-capture">Captura: carregando…</span><span class="version" id="header-version">v—</span></div></header><main id="main" tabindex="-1">{sections}</main></div><script src="/static/ui.js"></script><script src="/static/operations.js"></script><script src="/static/clips.js"></script><script src="/static/automation.js"></script><script src="/static/bot.js"></script><script src="/static/learning.js"></script><script src="/static/storage.js"></script><script src="/static/vod.js"></script></body></html>"""
