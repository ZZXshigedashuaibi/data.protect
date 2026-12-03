from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path

from .detector import LABELS
from .models import Entity, ParsedDocument, RiskAssessment


LEVEL_TEXT = {"low": "低风险", "medium": "中风险", "high": "高风险"}


def generate_report(path: Path, document: ParsedDocument, entities: list[Entity], assessment: RiskAssessment, display_name: str | None = None) -> None:
    rows = "".join(
        f"<tr><td>{index + 1}</td><td>{'第 ' + str(item.page) + ' 页' if item.page else '文档正文'}</td>"
        f"<td><span class='level {item.level}'>{LEVEL_TEXT[item.level]}</span></td><td>{item.score}</td>"
        f"<td>{escape(item.reason)}</td><td>{'<br>'.join(escape(text) for text in item.evidence)}</td></tr>"
        for index, item in enumerate(assessment.items)
    ) or "<tr><td colspan='6' class='empty'>未发现敏感信息</td></tr>"
    stats = "".join(
        f"<div class='stat'><b>{count}</b><span>{LABELS.get(kind, kind)}</span></div>"
        for kind, count in assessment.counts.items()
    ) or "<div class='stat'><b>0</b><span>敏感信息</span></div>"
    warnings = "".join(f"<li>{escape(message)}</li>" for message in document.warnings)
    html = f"""<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>隐私合规风险报告</title>
<style>body{{font-family:Arial,'Microsoft YaHei',sans-serif;color:#17202a;margin:0;background:#f5f7f8}}main{{max-width:1000px;margin:32px auto;background:#fff;padding:42px}}header{{border-bottom:3px solid #143d36;padding-bottom:22px}}h1{{margin:0 0 8px;font-size:28px}}.meta{{color:#65716f}}.summary{{display:flex;align-items:center;gap:24px;margin:28px 0;padding:20px;background:#eef4f2}}.score{{font-size:42px;font-weight:700}}.level{{font-weight:700}}.high{{color:#c4372c}}.medium{{color:#c07100}}.low{{color:#18794e}}.stats{{display:flex;gap:12px;margin:18px 0}}.stat{{border:1px solid #dce4e2;padding:14px 28px}}.stat b{{font-size:24px;display:block}}.stat span{{font-size:13px;color:#65716f}}table{{width:100%;border-collapse:collapse;font-size:14px}}th,td{{border:1px solid #dce4e2;padding:10px;text-align:left;vertical-align:top}}th{{background:#f0f4f3}}.note{{margin-top:24px;padding:18px;border-left:4px solid #d39a28;background:#fff8e8}}.empty{{text-align:center;color:#65716f}}footer{{margin-top:32px;color:#7c8785;font-size:12px}}</style></head>
<body><main><header><h1>文档隐私合规风险报告</h1><div class='meta'>文件：{escape(display_name or document.path.name)} · 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}</div></header>
<section class='summary'><div><div class='score'>{assessment.score}</div><div>综合风险分</div></div><div><h2 class='{assessment.level}'>{LEVEL_TEXT[assessment.level]}</h2><p>基于敏感信息类型、上下文组合关系与出现数量计算。</p></div></section>
<h2>敏感信息概览</h2><div class='stats'>{stats}</div><h2>风险条目</h2><table><thead><tr><th>#</th><th>位置</th><th>等级</th><th>分数</th><th>判断依据</th><th>脱敏证据</th></tr></thead><tbody>{rows}</tbody></table>
<div class='note'><strong>合规提示</strong><p>建议外发前核实接收目的与最小必要范围；高风险组合信息应优先删除或脱敏，并留存审批与传输记录。本报告用于文档外发自查，不替代专业法律意见。</p>{('<ul>' + warnings + '</ul>') if warnings else ''}</div>
<footer>依据《个人信息保护法》最小必要、目的限定与安全保护原则提供辅助自查。</footer></main></body></html>"""
    path.write_text(html, encoding="utf-8")
