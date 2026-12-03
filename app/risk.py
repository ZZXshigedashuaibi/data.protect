from __future__ import annotations

from collections import Counter, defaultdict

from .detector import LABELS
from .models import Entity, ParsedDocument, RiskAssessment, RiskItem


def level_for_score(score: int) -> str:
    if score >= 70:
        return "high"
    if score >= 35:
        return "medium"
    return "low"


def assess_risk(document: ParsedDocument, entities: list[Entity]) -> RiskAssessment:
    blocks = {block.id: block for block in document.blocks}
    scopes: dict[str, list[Entity]] = defaultdict(list)
    for entity in entities:
        block = blocks.get(entity.block_id)
        scope = block.scope_id if block and block.scope_id else entity.block_id
        scopes[scope].append(entity)

    items: list[RiskItem] = []
    for scope_id, group in scopes.items():
        types = {entity.type for entity in group}
        if {"NAME", "PHONE", "ADDRESS"} <= types:
            score, reason = 90, "姓名、手机号与地址在同一上下文中组合出现，可直接关联自然人。"
        elif {"ID_CARD", "PHONE"} <= types:
            score, reason = 78, "身份证号与手机号组合出现，具备较强身份关联能力。"
        elif {"NAME", "BANK_CARD"} <= types:
            score, reason = 68, "姓名与银行卡号组合出现，涉及身份与金融账户信息。"
        elif {"NAME", "PHONE"} <= types:
            score, reason = 55, "姓名与手机号组合出现，可定位并联系特定个人。"
        elif "BLACKLIST" in types:
            score, reason = 70, "命中自定义黑名单词汇，需强制脱敏并人工复核。"
        elif "ID_CARD" in types:
            score, reason = 45, "身份证号属于高敏感度个人信息。"
        elif len(types) >= 2:
            score, reason = 38, "同一上下文包含多类个人信息，存在组合识别风险。"
        else:
            score, reason = 20, "发现单条孤立个人信息。"
        page = next((entity.page for entity in group if entity.page), None)
        evidence = [f"{LABELS.get(entity.type, entity.type)}：{_preview(entity)}" for entity in group[:5]]
        items.append(RiskItem(scope_id, level_for_score(score), score, sorted(types), evidence, reason, page))

    items.sort(key=lambda item: item.score, reverse=True)
    counts = dict(Counter(entity.type for entity in entities))
    if not items:
        return RiskAssessment("low", 0, [], counts)
    diversity_bonus = min(10, max(0, len(counts) - 1) * 2)
    volume_bonus = min(10, max(0, len(entities) - 1))
    score = min(100, items[0].score + diversity_bonus + volume_bonus)
    return RiskAssessment(level_for_score(score), score, items, counts)


def _preview(entity: Entity) -> str:
    text = entity.text
    if len(text) <= 2:
        return text[0] + "*" if text else ""
    if entity.type == "EMAIL" and "@" in text:
        local, domain = text.split("@", 1)
        return (local[:1] + "***@" + domain)
    return text[:2] + "*" * min(6, max(1, len(text) - 4)) + text[-2:]
