"""Take the demo bar off the clinic and put a small end-session action in the footer."""
import pathlib
import sys

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
base = root / "templates" / "base.html"
css = root / "static" / "app.css"

html = base.read_text(encoding="utf-8")

start = html.find("{% if demo_active %}")
if start != -1:
    end = html.find("{% endif %}", start)
    if end != -1:
        html = html[:start] + html[end + len("{% endif %}"):]

if "end-session" not in html:
    anchor = '<div class="wrap foot-note">'
    form = ('<div class="wrap foot-session">{% if demo_active %}\n'
            '    <form class="end-session" method="post" action="{{ url_for(\'demo_exit\') }}">\n'
            '      <input type="hidden" name="csrf" value="{{ csrf_token() }}">\n'
            '      <button type="submit">إنهاء الجلسة</button>\n'
            '    </form>\n'
            '  {% endif %}</div>\n  ')
    if anchor in html:
        html = html.replace(anchor, form + anchor, 1)
    else:
        html = html.replace("</footer>", form + "</footer>", 1)

base.write_text(html, encoding="utf-8")

sheet = css.read_text(encoding="utf-8")
if ".end-session{" not in sheet:
    sheet += ("\n/* end of a demo session, in the footer ------------------------------- */\n"
              ".foot-session{display:flex;justify-content:flex-end;padding-block:0 6px}\n"
              ".foot-session form{margin:0}\n"
              ".end-session button{background:none;border:0;padding:2px 0;color:inherit;opacity:.75;\n"
              "  font:inherit;font-size:13px;text-decoration:underline;text-underline-offset:3px;cursor:pointer}\n"
              ".end-session button:hover{opacity:1}\n")
css.write_text(sheet, encoding="utf-8")

print("bar removed:", "demo-bar" not in base.read_text(encoding="utf-8"))
print("footer action:", "end-session" in base.read_text(encoding="utf-8"))
