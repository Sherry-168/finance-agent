# -*- coding: utf-8 -*-
"""阶段 A：把 ledger_glass.css 的令牌层从旧茶绿体系整体替换为粉紫玻璃体系。

只改设计令牌（:root 变量值）与字体令牌；所有布局/功能/响应式规则原样保留，
保证"功能零变更、不出格"。组件视觉覆盖层由阶段 B–D 追加在文件末尾。
"""
from pathlib import Path

P = Path(__file__).resolve().parent.parent / "frontend/assets/ledger_glass.css"
css = P.read_text(encoding="utf-8")

# 令牌值映射：旧值(含 CSS 变量定义中的值) -> 粉紫玻璃新值
REPL = {
    # 品牌色
    "#123B33": "#4A3B75", "#14584E": "#6A5C9E", "#0F6B5C": "#7B62C9",
    "#0B6B59": "#8B73D6", "#78B8A8": "#C7B4F2", "#E5F0EA": "#F0EBFC",
    "#D7F2EE": "#F3EEFF",
    # 中性/纸面
    "#1F2A26": "#3A3358", "#3C4A44": "#524A70", "#56635C": "#7E7796",
    "#6B776F": "#9589B5", "#F5F1E8": "#F7F4FF", "#FFFCF5": "#FFFFFF",
    "#EDE7DA": "#F0ECFB", "#D8D0C0": "#E5DFF5",
    # 侧栏
    "#E6F4F1": "#4C3B7A", "#A7CFC8": "#8E88A5", "#8FC2BA": "#8B73D6",
    # 语义色：超支/预警/收入
    "#A52A22": "#C2447A", "#F7DFDA": "#FDE8F2", "#D98B80": "#F0B8D3",
    "#B4422E": "#E86FA5", "#2F6E4F": "#55B9A8", "#E3EFE6": "#E6F8F2",
    "#9A5B0B": "#D99A44", "#F6E7C8": "#FFF1DD", "#D8B15E": "#EBCB96",
    "#93DDB4": "#A8DFD4", "#F2CE86": "#F5D9A6", "#F08673": "#F2A0BC",
    # 类别 8 色 -> 风格3 粉紫蓝序列
    "#0E7C69": "#F6A5C0", "#2F6FB0": "#A9BEF5", "#6C5BA8": "#C4A6EE",
    "#4B5A53": "#7FD8CC", "#9C4A5A": "#F28FA8", "#3D7A8C": "#8FB8F0",
    "#8A6A3B": "#F6C98E",
    # 印章
    "#B4473B": "#E86FA5",
}
count = 0
for old, new in REPL.items():
    n = css.count(old)
    if n:
        css = css.replace(old, new)
        count += n

# 字体令牌：标题宋体 -> 无衬线（粉紫玻璃不用宋体）
css = css.replace(
    '--font-title: "Noto Serif SC", "Source Han Serif SC", "Songti SC", "SimSun", serif;',
    '--font-title: "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif;',
)

P.write_text(css, encoding="utf-8")
print(f"token replacements: {count}")
print(f"wrote {P} ({len(css.splitlines())} lines)")
