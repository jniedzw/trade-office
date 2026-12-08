"""One set of line icons for My page, drawn on a 24 by 24 grid with round ends.

Each is the inside of an SVG, so every icon has the same size, line width and colour
(it takes the text colour around it). Use them in a template as {{ icon("phone") }}.
"""
from markupsafe import Markup

ICON_PATHS = {
    # Navigation
    "today": '<path d="M3.5 11 12 4l8.5 7"/><path d="M5.5 9.5V20h4.5v-5.5h4V20h4.5V9.5"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15.5" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "customers": '<circle cx="9" cy="8.5" r="3.5"/><path d="M2.5 20c.7-3.4 3.2-5.5 6.5-5.5s5.8 2.1 6.5 5.5"/>'
                 '<path d="M15.5 5.2a3.5 3.5 0 0 1 0 6.6M17.5 14.9c2 .8 3.4 2.6 4 5.1"/>',
    "money": '<path d="M16.5 6.8A3.6 3.6 0 0 0 9.6 8.3V12c0 3.3-1 5.6-3.1 7.5h11"/><path d="M6.5 12.8h7.5"/>',
    "settings": '<path d="M4 6.5h9M17.5 6.5H20M4 12h3M11.5 12H20M4 17.5h11M19.5 17.5h.5"/>'
                '<circle cx="15.3" cy="6.5" r="2.2"/><circle cx="9.2" cy="12" r="2.2"/><circle cx="17.3" cy="17.5" r="2.2"/>',
    "camera": '<path d="M4 8.5A1.5 1.5 0 0 1 5.5 7h2.2l1.5-2.2h5.6L16.3 7h2.2A1.5 1.5 0 0 1 20 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 17.5z"/><circle cx="12" cy="12.8" r="3.4"/>',
    # Admin pages
    "chart": '<path d="M4 20h16"/><path d="M7.5 16v-4M12 16V7M16.5 16v-6"/>',
    "form": '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4h6v3H9z"/><path d="m8.8 13.2 2.2 2.2 4.2-4.4"/>',
    "pause": '<path d="M9.5 6.5v11M14.5 6.5v11"/>',
    # Actions
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "phone": '<path d="M5.2 3.8h3.3l1.6 4.1-2.1 1.4a11.6 11.6 0 0 0 6.7 6.7l1.4-2.1 4.1 1.6v3.3a1.5 1.5 0 0 1-1.6 1.5'
             'A16.5 16.5 0 0 1 3.7 5.4a1.5 1.5 0 0 1 1.5-1.6z"/>',
    "pin": '<path d="M12 21s-6.5-6-6.5-11.3a6.5 6.5 0 0 1 13 0C18.5 15 12 21 12 21z"/><circle cx="12" cy="9.7" r="2.3"/>',
    "send": '<path d="M20.5 3.5 10 14"/><path d="m20.5 3.5-6.6 17-3.9-6.5-6.5-3.9z"/>',
    "check": '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    "close": '<path d="M6 6l12 12M18 6 6 18"/>',
    "chevron-right": '<path d="m9.5 6 6 6-6 6"/>',
    "chevron-left": '<path d="m14.5 6-6 6 6 6"/>',
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>',
    "more": '<circle cx="5.5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="18.5" cy="12" r="1.2"/>',
    "edit": '<path d="M4 20h4L19.2 8.8a2.1 2.1 0 0 0-3-3L5 17z"/><path d="m14.5 7.5 3 3"/>',
    "trash": '<path d="M4 7h16M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13"/>',
    "download": '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 20h14"/>',
    "logout": '<path d="M9.5 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h3.5M14.5 16l4-4-4-4M18.5 12H9"/>',
    # Things
    "job": '<rect x="3.5" y="7" width="17" height="13" rx="2"/><path d="M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7'
           'M3.5 12.5h17"/>',
    "quote": '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4h6v3H9zM8.5 11.5h7M8.5 15.5h4.5"/>',
    "invoice": '<path d="M6 3.5h12V21l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6M9 16h3"/>',
    "file": '<path d="M13.5 3.5H7A1.5 1.5 0 0 0 5.5 5v14A1.5 1.5 0 0 0 7 20.5h10a1.5 1.5 0 0 0 1.5-1.5V8.5z"/>'
            '<path d="M13.5 3.5v5h5"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4.5 20.5c1-3.8 3.9-6 7.5-6s6.5 2.2 7.5 6"/>',
    "user-plus": '<circle cx="10" cy="8" r="3.8"/><path d="M3 20.5c.9-3.7 3.6-5.8 7-5.8 1.3 0 2.5.3 3.5.9M18 14v6M15 17h6"/>',
    "history": '<path d="M4 12a8 8 0 1 0 2.4-5.7L4 8.5"/><path d="M4 4v4.5h4.5M12 8v4.5l3 2"/>',
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    "alert": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v5.5M12 16.5v.01"/>',
    "bank": '<path d="m3.5 9.5 8.5-5.5 8.5 5.5M5.5 10v7.5M10 10v7.5M14 10v7.5M18.5 10v7.5M3.5 20h17"/>',
    "bell": '<path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
    "star": '<path d="m12 3.8 2.5 5.1 5.6.8-4 3.9 1 5.6-5.1-2.7-5 2.7 1-5.6-4.1-3.9 5.6-.8z"/>',
    "tag": '<path d="M3.5 12.5v-8h8l9 9-8 8z"/><circle cx="8" cy="8.8" r="1.4"/>',
    "brush": '<path d="M14.5 4.5 19.5 9.5 11 18l-5-5z"/><path d="M6 13c-2 0-3 1.5-3 3.5V20h3.5C8.5 20 10 19 10 17"/>',
    "building": '<rect x="4.5" y="3.5" width="15" height="17" rx="1.5"/><path d="M9 7.5h1.5M13.5 7.5H15M9 11.5h1.5'
                'M13.5 11.5H15M10 20.5v-4h4v4"/>',
}


def icon(name, size=20):
    """Return one icon as an SVG, hidden from screen readers: the words next to it say what it is."""
    return Markup(
        f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">'
        f"{ICON_PATHS[name]}</svg>"
    )
