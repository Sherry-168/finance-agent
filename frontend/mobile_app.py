"""Launch the phone layout with the same views and callbacks as the desktop."""

import os

from app import MASCOT_PATH, create_app
from config import APP_TITLE
from ui.theme import APP_CSS, app_theme


def launch() -> None:
    os.environ.setdefault("NO_PROXY", "localhost,127.0.0.1")
    os.environ.setdefault("no_proxy", "localhost,127.0.0.1")
    mobile_css = MASCOT_PATH.with_name("ledger_mobile.css").read_text(encoding="utf-8")
    app = create_app()
    app.title = f"{APP_TITLE} · 手机端"
    app.launch(
        server_name=os.getenv("MOBILE_FRONTEND_HOST", "127.0.0.1"),
        server_port=int(os.getenv("MOBILE_FRONTEND_PORT", "7861")),
        theme=app_theme(),
        css=f"{APP_CSS}\n{mobile_css}",
        head="""<meta name="ledger-layout" content="mobile">
<script>
    const phoneLayout = matchMedia("(max-width: 760px)");
    const syncPhoneLayout = () => document.documentElement.classList.toggle("ledger-phone", phoneLayout.matches);
    syncPhoneLayout();
    phoneLayout.addEventListener("change", syncPhoneLayout);
    const viewport = document.querySelector('meta[name="viewport"]');
    if (viewport && !viewport.content.includes("viewport-fit")) viewport.content += ", viewport-fit=cover";
</script>""",
        show_error=True,
        allowed_paths=[str(MASCOT_PATH.parent)],
    )


if __name__ == "__main__":
    launch()
