from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any

from .fpe import FF31FormatCipher, FPEError


class AIPlanError(ValueError):
    pass


ALGORITHM_NAMES = {
    "ff3-1": "保格式加密",
    "aes-128": "可逆加密",
    "sm4": "国密级脱敏",
    "sha-256": "不可逆摘要",
    "mask": "字符遮盖",
}

SENSITIVE_TYPES = {
    "name": {
        "label": "姓名",
        "aliases": ("客户姓名", "联系人姓名", "联系人", "姓名", "名字", "name", "fullname", "full_name"),
        "field_markers": ("姓名", "名字", "联系人", "name", "fullname", "contactname"),
        "mask": (1, 0),
    },
    "phone": {
        "label": "电话",
        "aliases": ("联系电话", "手机号码", "手机号", "手机", "电话号码", "电话", "phone", "mobile", "tel"),
        "field_markers": ("手机号", "手机", "电话", "phone", "mobile", "tel"),
        "mask": (3, 4),
    },
    "address": {
        "label": "地址",
        "aliases": ("收货地址", "联系地址", "家庭住址", "住址", "地址", "address", "location", "addr"),
        "field_markers": ("地址", "住址", "address", "location", "addr"),
        "mask": (3, 0),
    },
    "id_card": {
        "label": "身份证",
        "aliases": ("身份证号码", "身份证号", "身份证", "证件号码", "证件号", "id_card", "idcard"),
        "field_markers": ("身份证", "证件号", "证件号码", "idcard", "identitycard", "certno"),
        "mask": (0, 4),
    },
    "email": {
        "label": "邮箱",
        "aliases": ("电子邮箱", "邮件地址", "邮箱", "邮件", "email", "e-mail"),
        "field_markers": ("邮箱", "邮件", "email", "mail"),
        "mask": (2, 0),
    },
    "bank_card": {
        "label": "银行卡",
        "aliases": ("银行卡号", "银行卡", "银行账号", "卡号", "bank_card", "bankcard"),
        "field_markers": ("银行卡", "银行账号", "卡号", "bankcard", "accountno"),
        "mask": (4, 4),
    },
}

_CHINESE_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _normalized(value: str) -> str:
    return re.sub(r"[\s_.\-/]+", "", value.lower())


def _has_term(text: str, term: str) -> bool:
    if re.fullmatch(r"[A-Za-z0-9_-]+", term):
        return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])", text, re.IGNORECASE))
    return term.lower() in text.lower()


def _number(value: str) -> int | None:
    if value.isdigit():
        return int(value)
    if value == "十":
        return 10
    if "十" in value:
        left, _, right = value.partition("十")
        tens = _CHINESE_DIGITS.get(left, 1) if left else 1
        ones = _CHINESE_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(value) == 1:
        return _CHINESE_DIGITS.get(value)
    return None


def _field_type(field: str, values: list[str]) -> str | None:
    compact = _normalized(field)
    for kind, spec in SENSITIVE_TYPES.items():
        if any(_normalized(marker) in compact for marker in spec["field_markers"]):
            return kind
    populated = [value.strip() for value in values if value.strip()]
    if populated and all(re.fullmatch(r"1[3-9]\d{9}", value) for value in populated):
        return "phone"
    if populated and all(re.fullmatch(r"\d{17}[\dXx]", value) for value in populated):
        return "id_card"
    if populated and all(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) for value in populated):
        return "email"
    return None


def _sample_values(task: dict[str, Any], field: str) -> list[str]:
    return [
        str(row.get(field, ""))
        for row in task.get("sample", [])
        if row.get(field) not in {None, ""}
        and not (task["source"]["format"] == "xlsx" and str(row.get(field, "")).startswith("="))
    ]


def _detect_algorithm(text: str) -> str | None:
    lowered = text.lower()
    if re.search(r"保留(?:开头|前|末尾|末|后).{0,5}位|掩码|遮盖|打码", lowered):
        return "mask"
    if "ff3" in lowered or "保格式" in lowered or "格式不变" in lowered:
        return "ff3-1"
    if "aes" in lowered or re.search(r"(?<!不)可逆加密", lowered):
        return "aes-128"
    if "sm4" in lowered or "国密" in lowered:
        return "sm4"
    if "sha" in lowered or "哈希" in lowered or "摘要" in lowered or "不可逆" in lowered:
        return "sha-256"
    return None


def _keep_counts(text: str) -> tuple[int | None, int | None]:
    number_pattern = r"([0-9一二三四五六七八九十两]+)"
    start_match = re.search(rf"(?:保留|留)(?:开头|前){number_pattern}位", text)
    end_match = re.search(rf"(?:保留|留)(?:末尾|末|后){number_pattern}位", text)
    return (
        _number(start_match.group(1)) if start_match else None,
        _number(end_match.group(1)) if end_match else None,
    )


def _rule_description(rule: dict[str, Any]) -> str:
    algorithm = rule["algorithm"]
    if algorithm == "mask":
        pieces = [ALGORITHM_NAMES[algorithm]]
        if rule["keep_start"]:
            pieces.append(f"保留前 {rule['keep_start']} 位")
        if rule["keep_end"]:
            pieces.append(f"保留后 {rule['keep_end']} 位")
        if not rule["keep_start"] and not rule["keep_end"]:
            pieces.append("全部遮盖")
        return " · ".join(pieces)
    if algorithm == "sha-256":
        return "加盐 SHA-256 · 不可逆"
    mode = "可逆" if rule.get("reversible") else "永久脱敏"
    return f"{ALGORITHM_NAMES[algorithm]} · {mode}"


def _export_plan(task: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any]:
    source = task["source"]
    extension = "csv" if source["type"] == "mysql" else source["format"].lower()
    stem = Path(source["name"]).stem if source["type"] == "file" else source["name"].replace(".", "_")
    suffix = "FPE" if rules and all(rule["algorithm"] == "ff3-1" for rule in rules) else "脱敏"
    notes = {
        "xlsx": "保留原工作表样式、公式与合并单元格",
        "csv": "保留字段顺序与原分隔方式",
        "txt": "保留原文本标签、空行与换行格式",
        "json": "保留对象层级与非文本数据类型",
    }
    return {
        "format": extension.upper(),
        "file_name": f"{stem}_{suffix}.{extension}",
        "preserve_structure": True,
        "description": notes.get(extension, "按原字段顺序导出处理结果"),
    }


def build_ai_plan(task: dict[str, Any], prompt: str) -> dict[str, Any]:
    prompt = prompt.strip()
    if not prompt:
        raise AIPlanError("请输入任务要求")

    clauses = [part.strip() for part in re.split(r"[，,；;。\n]+", prompt) if part.strip()]
    requested_types = {
        kind for kind, spec in SENSITIVE_TYPES.items()
        if any(_has_term(prompt, alias) for alias in spec["aliases"])
    }
    select_all = any(term in prompt.lower() for term in ("全部字段", "所有字段", "整表", "全表"))
    generic_sensitive = any(term in prompt for term in ("敏感字段", "敏感信息", "隐私字段", "个人信息"))
    field_types: dict[str, str | None] = {}
    selected: list[str] = []

    for field in task.get("fields", []):
        values = _sample_values(task, field)
        kind = _field_type(field, values)
        field_types[field] = kind
        compact_field = _normalized(field)
        direct = len(compact_field) >= 2 and compact_field in _normalized(prompt)
        if select_all or direct or (kind in requested_types) or (generic_sensitive and kind is not None):
            selected.append(field)

    matched_types = {field_types[field] for field in selected if field_types[field]}
    unmatched = [SENSITIVE_TYPES[kind]["label"] for kind in requested_types - matched_types]
    if not selected:
        available = "、".join(task.get("fields", [])[:12])
        suffix = f"，当前字段为：{available}" if available else ""
        raise AIPlanError(f"没有从要求中匹配到可处理字段{suffix}")

    detected_algorithms = {algorithm for clause in clauses if (algorithm := _detect_algorithm(clause))}
    global_scope = len(clauses) == 1 or any(
        term in prompt for term in ("全部", "所有", "整表", "全表", "统一", "默认")
    )
    global_algorithm = next(iter(detected_algorithms)) if len(detected_algorithms) == 1 and global_scope else None
    rules: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    warnings = [f"未找到“{label}”对应字段，请人工确认字段名称" for label in unmatched]
    cipher = FF31FormatCipher()

    for field in selected:
        kind = field_types[field]
        spec = SENSITIVE_TYPES.get(kind or "", {})
        aliases = tuple(spec.get("aliases", ()))
        related = [
            clause for clause in clauses
            if _normalized(field) in _normalized(clause) or any(_has_term(clause, alias) for alias in aliases)
        ]
        context = "，".join(related) or prompt
        algorithm = _detect_algorithm(context) or global_algorithm or "mask"
        local_irreversible = bool(re.search(r"不可逆|永久脱敏|不保留.{0,4}密钥", context))
        values = _sample_values(task, field)
        rule: dict[str, Any] = {"field": field, "algorithm": algorithm}

        keep_start, keep_end = _keep_counts(context)
        if keep_start is not None or keep_end is not None:
            rule = {
                "field": field,
                "algorithm": "mask",
                "keep_start": keep_start or 0,
                "keep_end": keep_end or 0,
                "mask_char": "*",
            }
        elif algorithm == "mask":
            defaults = spec.get("mask", (0, 0))
            rule.update({"keep_start": defaults[0], "keep_end": defaults[1], "mask_char": "*"})
        elif algorithm == "ff3-1":
            radix = "10" if values and all(
                value.isdigit() or (len(value) == 18 and value[:-1].isdigit() and value[-1] in "Xx")
                for value in values
            ) else "26" if values and all(re.fullmatch(r"[A-Za-z]+", value) for value in values) else "auto"
            tweak = secrets.token_hex(7).upper()
            try:
                for value in values:
                    cipher.encrypt(value, bytes(16), tweak, radix)
                rule.update({"radix": radix, "tweak": tweak, "reversible": not local_irreversible})
            except FPEError:
                defaults = spec.get("mask", (0, 0))
                rule = {
                    "field": field,
                    "algorithm": "mask",
                    "keep_start": defaults[0],
                    "keep_end": defaults[1],
                    "mask_char": "*",
                }
                warnings.append(f"“{field}”的样例不满足保格式加密安全域，已改为字符遮盖")
        elif algorithm in {"aes-128", "sm4"}:
            rule["reversible"] = not local_irreversible

        rules.append(rule)
        decisions.append({
            "field": field,
            "type": spec.get("label", "指定字段"),
            "algorithm": rule["algorithm"],
            "algorithm_name": ALGORITHM_NAMES[rule["algorithm"]],
            "configuration": _rule_description(rule),
            "reason": "依据字段名称、样例格式和自然语言要求自动生成",
        })

    export = _export_plan(task, rules)
    return {
        "task_id": task["task_id"],
        "prompt": prompt,
        "summary": f"已生成 {len(rules)} 个字段规则，确认后将导出 {export['format']} 脱敏文件",
        "rules": rules,
        "decisions": decisions,
        "export": export,
        "warnings": warnings,
        "requires_confirmation": True,
        "engine": "local-intent-v1",
    }
