from __future__ import annotations

import html


def run(title: str = "My Site", subtitle: str = "Welcome", sections: list[str] | None = None) -> dict:
    """Generate a clean responsive HTML5 page scaffold."""
    safe_title = html.escape(str(title))
    safe_subtitle = html.escape(str(subtitle))
    items = sections or ["关于我们", "核心能力", "联系我们"]
    nav_links = "\n".join(
        f'      <a href="#sec-{idx}">{html.escape(str(label))}</a>'
        for idx, label in enumerate(items, start=1)
    )
    section_blocks = "\n".join(
        f"""    <section id="sec-{idx}" class="card">
      <h2>{html.escape(str(label))}</h2>
      <p>此处补充「{html.escape(str(label))}」的详细内容。</p>
    </section>"""
        for idx, label in enumerate(items, start=1)
    )
    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="description" content="{safe_subtitle}" />
  <title>{safe_title}</title>
  <style>
    body {{ font-family: system-ui, sans-serif; margin: 0; line-height: 1.6; color: #1f2937; }}
    header, main, footer {{ max-width: 960px; margin: 0 auto; padding: 1.5rem; }}
    nav a {{ margin-right: 1rem; color: #2563eb; text-decoration: none; }}
    .card {{ padding: 1.25rem; margin: 1rem 0; border: 1px solid #e5e7eb; border-radius: 12px; }}
  </style>
</head>
<body>
  <header>
    <h1>{safe_title}</h1>
    <p>{safe_subtitle}</p>
    <nav>
{nav_links}
    </nav>
  </header>
  <main>
{section_blocks}
  </main>
  <footer>
    <small>&copy; {safe_title}</small>
  </footer>
</body>
</html>
"""
    return {
        "html": page,
        "summary": f"已生成包含 {len(items)} 个区块的响应式页面骨架。",
    }
