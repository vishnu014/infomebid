from django import template
from django.templatetags.static import static
from django.utils.html import format_html

register = template.Library()


@register.filter
def rgba(hex_color, alpha="0.2"):
    try:
        h = hex_color.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        return f"rgba({r},{g},{b},{alpha})"
    except Exception:
        return f"rgba(47,123,255,{alpha})"


def _initials(name):
    return ("".join(p[0] for p in (name or "?").split()[:2]) or "?").upper()


@register.simple_tag
def avatar(image, name="", size=48, extra_class=""):
    """Photo when available, otherwise a coloured initials avatar."""
    if image:
        return format_html('<img src="{}" alt="{}" class="tb-avatar {}" style="width:{}px;height:{}px" loading="lazy">',
                           image.url, name, extra_class, size, size)
    return format_html('<span class="tb-avatar tb-avatar--initials {}" style="width:{}px;height:{}px;'
                       'font-size:{}px" aria-label="{}">{}</span>', extra_class, size, size, max(10, int(size * 0.38)),
                       name, _initials(name))


@register.simple_tag
def team_logo(team, size=40):
    src = team.logo.url if team.logo else static("img/team-default.svg")
    return format_html('<img src="{}" alt="{} logo" class="tb-logo" style="width:{}px;height:{}px">', src, team.name,
                       size, size)


@register.filter
def pct(value, total):
    try:
        return round(100 * float(value) / float(total)) if float(total) else 0
    except (TypeError, ValueError):
        return 0
