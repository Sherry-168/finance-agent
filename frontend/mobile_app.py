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

    // viewport-fit=cover 让页面画到刘海/圆角区域，配合 CSS 的 safe-area 内边距适配各机型
    const viewport = document.querySelector('meta[name="viewport"]');
    const viewportContent = "width=device-width, initial-scale=1, viewport-fit=cover";
    if (viewport) {
        let content = viewport.content || "";
        if (!content.includes("width=device-width")) content = "width=device-width, initial-scale=1";
        if (!content.includes("viewport-fit")) content += ", viewport-fit=cover";
        viewport.content = content;
    } else {
        const meta = document.createElement("meta");
        meta.name = "viewport";
        meta.content = viewportContent;
        document.head.appendChild(meta);
    }

    // iOS Safari 的地址栏会伸缩，100vh / 100dvh 在部分机型上仍会留白。
    // 用真实 innerHeight 写一个 --ledger-vh，CSS 统一按它定高，兼容所有手机。
    let vhTimer = 0;
    const setLedgerVh = () => {
        const height = window.innerHeight || document.documentElement.clientHeight || 0;
        if (height > 0) document.documentElement.style.setProperty("--ledger-vh", height + "px");
    };
    const scheduleVh = () => {
        cancelAnimationFrame(vhTimer);
        vhTimer = requestAnimationFrame(setLedgerVh);
    };
    setLedgerVh();
    addEventListener("resize", scheduleVh, { passive: true });
    addEventListener("orientationchange", () => setTimeout(setLedgerVh, 120));
    addEventListener("pageshow", setLedgerVh);
</script>""",
        show_error=True,
        allowed_paths=[str(MASCOT_PATH.parent)],
    )


if __name__ == "__main__":
    launch()
