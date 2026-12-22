"""author:AI_orion 为导出的配置手册生成离线目录。"""

from html import escape
from urllib.parse import quote


_STYLE = """
:root {
  color-scheme: light;
  color: #173236;
  background: #edf4f1;
  font: 16px/1.6 "Segoe UI", "Microsoft YaHei", system-ui, sans-serif;
}
* { box-sizing: border-box; }
body { margin: 0; }
main {
  width: min(100% - 2rem, 46rem);
  margin: clamp(1.5rem, 8vw, 4rem) auto;
}
header { margin-bottom: 1.5rem; }
h1 {
  margin: 0;
  font-size: clamp(1.65rem, 4vw, 2.5rem);
  line-height: 1.2;
  overflow-wrap: anywhere;
}
header p { margin: .7rem 0 0; color: #496462; }
ul {
  margin: 0;
  padding: 0;
  list-style: none;
  overflow: hidden;
  border: 1px solid #c9d9d3;
  border-radius: .8rem;
  background: #fff;
}
li + li { border-top: 1px solid #dbe7e2; }
a {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  padding: .8rem 1rem;
  color: #086660;
  font-weight: 600;
  text-decoration: none;
  overflow-wrap: anywhere;
}
a:hover, a:focus-visible {
  background: #edf9f5;
  text-decoration: underline;
}
a:focus-visible { outline: 2px solid #08736b; outline-offset: -2px; }
a span:last-child { flex: none; }
"""


def render_index(label: str, items: list[tuple[str, str]]) -> str:
    title = escape(label)
    links = []
    for item_title, path in items:
        href = "./" + quote(path, safe="/")
        links.append(
            f'<li><a href="{href}"><span>{escape(item_title)}</span>'
            '<span aria-hidden="true">→</span></a></li>'
        )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>{_STYLE}</style>
</head>
<body>
  <main>
    <header>
      <h1>{title}</h1>
      <p>解压整个压缩包后，选择手册打开原文。</p>
    </header>
    <nav aria-label="手册目录">
      <ul>{"".join(links)}</ul>
    </nav>
  </main>
</body>
</html>
"""
