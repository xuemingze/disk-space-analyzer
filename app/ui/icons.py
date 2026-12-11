"""Minimalist SVG vector icon and brand emblem renderer for the Warm Light UI."""

from typing import Dict
from PySide6.QtCore import Qt, QByteArray, QRectF
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor
from PySide6.QtSvg import QSvgRenderer


_ICON_SVGS: Dict[str, str] = {
    # Pie-chart overview icon (matches Purrge "概览")
    "overview": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21.21 15.89A10 10 0 1 1 8 2.83"/>
            <path d="M22 12A10 10 0 0 0 12 2v10z"/>
        </svg>
    """,
    # Folder organize icon
    "organizer": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <path d="M3 7a2 2 0 0 1 2-2h4.6a2 2 0 0 1 1.6.8l1.2 1.6a2 2 0 0 0 1.6.8H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>
            <path d="M8 13h8"/>
        </svg>
    """,
    # Sparkle / AI automation icon (matches Purrge "AI 引擎")
    "automation": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 3l1.9 5.3L19 10.2l-5.1 1.9L12 17.4l-1.9-5.3L5 10.2l5.1-1.9z"/>
            <path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>
        </svg>
    """,
    # Shield / guard icon (matches Purrge "守护")
    "shield": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>
            <path d="M9 12l2 2 4-4"/>
        </svg>
    """,
    # Layers / duplicate merge icon
    "dedup": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <rect x="8" y="8" width="12" height="12" rx="2.5"/>
            <path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>
        </svg>
    """,
    # Grid / app manager icon
    "apps": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3" y="3" width="7.5" height="7.5" rx="2"/>
            <rect x="13.5" y="3" width="7.5" height="7.5" rx="2"/>
            <rect x="3" y="13.5" width="7.5" height="7.5" rx="2"/>
            <rect x="13.5" y="13.5" width="7.5" height="7.5" rx="2"/>
        </svg>
    """,
    # Sliders / settings icon (matches Purrge "设置")
    "settings": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <line x1="4" y1="8" x2="20" y2="8"/>
            <circle cx="9" cy="8" r="2.2" fill="#EFEFF1"/>
            <line x1="4" y1="16" x2="20" y2="16"/>
            <circle cx="15" cy="16" r="2.2" fill="#EFEFF1"/>
        </svg>
    """,
    # Speed / task gauge icon (matches Purrge "网速")
    "tasks": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <path d="M4.5 16.5a8.5 8.5 0 1 1 15 0"/>
            <path d="M12 13l3.5-3.5"/>
            <circle cx="12" cy="13.5" r="1.4" fill="{color}"/>
        </svg>
    """,
    # Sub-nav minimal icons
    "monitor": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6z"/>
            <circle cx="12" cy="12" r="2.5"/>
        </svg>
    """,
    "schedule": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="12" cy="12" r="9"/>
            <polyline points="12 7 12 12 15.5 14"/>
        </svg>
    """,
    "bolt": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>
        </svg>
    """,
    "terminal": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="4 17 10 11 4 5"/>
            <line x1="12" y1="19" x2="20" y2="19"/>
        </svg>
    """,
    "globe": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="12" cy="12" r="9"/>
            <line x1="3" y1="12" x2="21" y2="12"/>
            <path d="M12 3a14 14 0 0 1 0 18 14 14 0 0 1 0-18z"/>
        </svg>
    """,
    "arrow_left": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <line x1="19" y1="12" x2="5" y2="12"/>
            <polyline points="12 19 5 12 12 5"/>
        </svg>
    """,
    "chevron_right": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="9 18 15 12 9 6"/>
        </svg>
    """,
}


_BRAND_EMBLEM_SVG = """
<svg viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="bgGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#FFF7EE"/>
      <stop offset="100%" stop-color="#FCE4CA"/>
    </linearGradient>
    <linearGradient id="furGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#C87E45"/>
      <stop offset="100%" stop-color="#A6602C"/>
    </linearGradient>
    <linearGradient id="earInnerGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#FFB6A3"/>
      <stop offset="100%" stop-color="#F28C78"/>
    </linearGradient>
    <linearGradient id="muzzleGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#FFF2DF"/>
      <stop offset="100%" stop-color="#F6D8B4"/>
    </linearGradient>
  </defs>
  <!-- Warm rounded squircle backdrop -->
  <rect x="2" y="2" width="60" height="60" rx="16" fill="url(#bgGrad)" stroke="#F4D5B5" stroke-width="1.5"/>

  <!-- Original cute minimalist cartoon mouse face (face-only, warm caramel palette) -->
  <!-- Big round ears -->
  <circle cx="17.5" cy="21.5" r="10.2" fill="url(#furGrad)"/>
  <circle cx="46.5" cy="21.5" r="10.2" fill="url(#furGrad)"/>
  <circle cx="17.8" cy="21.8" r="6.4" fill="url(#earInnerGrad)"/>
  <circle cx="46.2" cy="21.8" r="6.4" fill="url(#earInnerGrad)"/>

  <!-- Head silhouette -->
  <ellipse cx="32" cy="34.5" rx="16.5" ry="15.2" fill="url(#furGrad)"/>
  <!-- Little cute forehead fur tuft -->
  <path d="M29.2 19.6 C30.5 16.5, 33.2 16.3, 32.8 19.8 C34.5 17.6, 36.6 18.4, 35.0 21.0 Z" fill="#B86E38"/>

  <!-- Soft cream lower face / muzzle & chubby cheeks -->
  <ellipse cx="32" cy="40.5" rx="12.2" ry="8.4" fill="url(#muzzleGrad)"/>
  <!-- Subtle blush dots -->
  <ellipse cx="21.2" cy="39.2" rx="2.6" ry="1.6" fill="#F4978E" opacity="0.55"/>
  <ellipse cx="42.8" cy="39.2" rx="2.6" ry="1.6" fill="#F4978E" opacity="0.55"/>

  <!-- Bright friendly oval eyes with crisp sparkle -->
  <ellipse cx="25.5" cy="32.2" rx="3.4" ry="4.1" fill="#FFFFFF"/>
  <ellipse cx="38.5" cy="32.2" rx="3.4" ry="4.1" fill="#FFFFFF"/>
  <ellipse cx="26.1" cy="32.6" rx="1.9" ry="2.5" fill="#231F20"/>
  <ellipse cx="37.9" cy="32.6" rx="1.9" ry="2.5" fill="#231F20"/>
  <circle cx="26.8" cy="31.3" r="0.9" fill="#FFFFFF"/>
  <circle cx="38.6" cy="31.3" r="0.9" fill="#FFFFFF"/>
  <!-- Playful curved eyebrows -->
  <path d="M22.2 26.8 Q25.5 24.8 28.4 26.5" fill="none" stroke="#6E3B16" stroke-width="1.3" stroke-linecap="round"/>
  <path d="M35.6 26.5 Q38.5 24.8 41.8 26.8" fill="none" stroke="#6E3B16" stroke-width="1.3" stroke-linecap="round"/>

  <!-- Cute shiny dark button nose -->
  <ellipse cx="32" cy="37.6" rx="3.1" ry="2.2" fill="#2B1D14"/>
  <ellipse cx="31.1" cy="36.9" rx="0.9" ry="0.55" fill="#FFFFFF" opacity="0.75"/>

  <!-- Cheerful smile -->
  <path d="M27.6 41.8 Q32 45.6 36.4 41.8" fill="none" stroke="#6E3B16" stroke-width="1.6" stroke-linecap="round"/>

  <!-- Delicate minimalist whiskers -->
  <path d="M12.5 36.8 L19.2 38.0 M12.2 40.6 L19.0 40.2" stroke="#7A4420" stroke-width="1.2" stroke-linecap="round" opacity="0.8"/>
  <path d="M51.5 36.8 L44.8 38.0 M51.8 40.6 L45.0 40.2" stroke="#7A4420" stroke-width="1.2" stroke-linecap="round" opacity="0.8"/>
</svg>
"""


def render_svg_pixmap(svg_str: str, size: int = 18, dpr: int = 2) -> QPixmap:
    """Render an SVG string into a crisp high-DPI QPixmap."""
    px_size = size * dpr
    pixmap = QPixmap(px_size, px_size)
    pixmap.fill(Qt.transparent)
    renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, px_size, px_size))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def get_svg_icon(name: str, color: str = "#52525B", active_color: str = "#F08328", size: int = 18) -> QIcon:
    """Return a dual-state QIcon (normal gray + active/checked warm orange)."""
    template = _ICON_SVGS.get(name)
    if not template:
        return QIcon()
    icon = QIcon()
    normal_pm = render_svg_pixmap(template.format(color=color), size=size)
    active_pm = render_svg_pixmap(template.format(color=active_color), size=size)
    icon.addPixmap(normal_pm, QIcon.Normal, QIcon.Off)
    icon.addPixmap(active_pm, QIcon.Normal, QIcon.On)
    icon.addPixmap(active_pm, QIcon.Active, QIcon.On)
    icon.addPixmap(active_pm, QIcon.Selected, QIcon.On)
    return icon


def get_brand_emblem_pixmap(size: int = 40) -> QPixmap:
    """Return the warm squircle brand emblem pixmap (original cute mouse face)."""
    return render_svg_pixmap(_BRAND_EMBLEM_SVG, size=size, dpr=2)


def get_brand_window_icon() -> QIcon:
    """Return multi-resolution QIcon for window titlebar and taskbar."""
    icon = QIcon()
    for sz in (24, 32, 48, 64):
        icon.addPixmap(render_svg_pixmap(_BRAND_EMBLEM_SVG, size=sz, dpr=2))
    return icon
