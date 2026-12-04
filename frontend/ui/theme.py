"""主题样式：读取 assets/ledger_glass.css 并以自定义 CSS 注入 Blocks。

粉紫玻璃为唯一视觉来源（阶段 A）；旧 style.css 保留作历史备份，不再注入。
"""

from pathlib import Path

import gradio as gr

_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

# 全局统一字体：正文、标题、数字共用一套本地字体栈（与 ledger_glass.css --font-ui 一致）
FONT_SANS = "'PingFang SC', 'Microsoft YaHei', 'Noto Sans SC', -apple-system, 'Segoe UI', sans-serif"
FONT_NUM = FONT_SANS
FONT_TITLE = FONT_SANS


def load_css() -> str:
    """读取自定义样式，供 gr.Blocks(css=...) 注入。"""
    css_path = _ASSETS_DIR / "ledger_glass.css"
    if not css_path.exists():
        return ""
    return css_path.read_text(encoding="utf-8")


APP_CSS = load_css()


def app_theme() -> gr.themes.Base:
    """主题色与自定义 CSS 保持一致的浅色主题。"""
    return gr.themes.Soft(
        primary_hue=gr.themes.colors.purple,
        secondary_hue=gr.themes.colors.pink,
        neutral_hue=gr.themes.colors.slate,
        radius_size=gr.themes.sizes.radius_lg,
        # 只用本地系统字体（PingFang SC 优先，去掉 Inter），避免离线 / 内网评审环境加载外链字体失败
        font=FONT_SANS,
    )
