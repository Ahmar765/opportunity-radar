"""Render focused server routes from the shared application shell."""
import re
from pathlib import Path

PAGES = {"/sources": ("Spreadsheets", [0]),
         "/verification": ("Website verification", [1, 3, 4]),
         "/quality": ("Data quality", [2]),
         "/radar": ("Opportunity Radar", []),
         "/settings": ("Settings", [])}

ICONS = {
    '/sources': '<path d="M4 4h16v16H4zM4 10h16M10 4v16"/>',
    '/verification': '<path d="m9 12 2 2 4-4M12 3l8 3v6c0 5-8 9-8 9s-8-4-8-9V6z"/>',
    '/quality': '<path d="M4 20V4m0 16h17M8 16v-4m5 4V7m5 9v-7"/>',
    '/radar': '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4"/><path d="m12 12 7-7M12 2v2M2 12h2m16 0h2M12 20v2"/>',
    '/settings': '<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3"/><circle cx="15" cy="17" r="3"/>',
}
DESCRIPTIONS = {
    '/sources': 'Bring your business data together. Choose a sheet, then map the details.',
    '/verification': 'Check business details, review the evidence, and download cleaner data.',
    '/quality': 'See how complete, consistent, and supported your business data is.',
    '/radar': 'Discover service opportunities and turn business signals into your next conversation.',
    '/settings': 'Manage your shared search connection and keep track of your credits.',
}


def icon(path):
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + ICONS[path] + '</svg>'


def render(template, path):
    path = "/verification" if path == "/" else path
    title, selected = PAGES[path]
    body = re.search(r"<main>(.*?)</main>", template, re.S).group(1)
    sections = re.findall(r"<section\b.*?</section>", body, re.S)
    if len(sections) != 5:
        raise ValueError("Unexpected page template sections")
    nav = '<aside class="app-sidebar"><a class="app-brand" href="/radar"><span class="app-brand-mark">' + icon('/radar') + '</span><span>Verifier<span class="app-brand-subtitle">BUSINESS WORKSPACE</span></span></a><p class="workspace-label">WORKSPACE</p><nav class="app-nav" aria-label="Main navigation">' + "".join(
        f'<a href="{url}"' + (' aria-current="page"' if url == path else '') + f'>{icon(url)}<span>{label}</span></a>'
        for url, (label, _) in PAGES.items()) + '</nav><div class="sidebar-note"><span class="sidebar-note-mark">' + icon('/verification') + '</span><strong>Better evidence.<br>Better opportunities.</strong><p>Your data, checks, and next steps in one place.</p></div><p class="sidebar-footer">Spreadsheet Verifier</p></aside>'
    content = ''.join(sections[index] for index in selected)
    if path == '/settings':
        content = Path(__file__).with_name('settings.html').read_text(encoding='utf-8')
    if path == "/sources":
        content += '<p class="page-next">Once your columns are mapped, <a href="/verification">run website verification →</a></p>'
    elif path == "/quality":
        content += '<p class="page-next"><a href="/verification">Run checks and download updated data</a> · <a href="/radar">Explore opportunities</a></p>'
    output = template.replace('<title>Spreadsheet Verifier</title>', f'<title>{title} · Spreadsheet Verifier</title>')
    output = output.replace('<h1>Spreadsheet Verifier</h1>', f'<h1>{title}</h1>')
    output = output.replace('<body>', '<body class="app-shell" data-page="' + path.lstrip('/') + '"><a class="skip-link" href="#main-content">Skip to content</a>')
    output = re.sub(r'<main>.*?</main>', lambda _: nav + '<main id="main-content"><p id="page-notice" role="status"></p>' + content + '</main>', output, flags=re.S)
    if path != "/radar":
        output = output.replace('<script src="/radar.js" defer></script>', '')
    if path in ('/radar', '/settings'):
        output = re.sub(r'<script>.*?</script>', '', output, flags=re.S)
        output = output.replace('Loading spreadsheet…', 'Business opportunities, contact checks and filtered exports')
    if path == '/settings':
        output = output.replace('</head>', '<script src="/settings.js" defer></script></head>')
        output = re.sub(r'<p id="source-description">.*?</p>', '<p id="source-description">Shared search connection and usage</p>', output)
    header = '<header class="workspace-header"><div><p class="workspace-eyebrow">YOUR BUSINESS WORKSPACE</p><h1>' + title + '</h1><p id="source-description">' + DESCRIPTIONS[path] + '</p></div><a class="workspace-shortcut" href="/sources">' + icon('/sources') + '<span>Manage spreadsheets</span></a></header>'
    output = output.replace(nav, '', 1)
    output = re.sub(r'<header>.*?</header>', lambda _: nav + header, output, flags=re.S)
    output = output.replace('</head>', '<link rel="stylesheet" href="/ui.css?v=2"><script src="/ui.js?v=2" defer></script></head>')
    return output.encode('utf-8')
