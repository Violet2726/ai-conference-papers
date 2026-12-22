"""Conservative bilingual cues for manual review. No inference of semantic equivalence."""

import re
import unicodedata

_SENTENCE = re.compile(r"(?<!\d)[.。!?！？]+|\.(?!\d)|[\n\r]{2,}")
_NEGATED_CAUSALITY = re.compile(
    r"\b(?:(?:does|do|did|can|could|would|is|are|has|have)\s+not|cannot|"
    r"(?:does|do|did|ca|could|is|are|has|have)n['’]t|fails?\s+to|insufficient\s+to)\s+"
    r"(?:(?:alone|by\s+itself|necessarily|directly|conclusively)\s+){0,2}"
    r"(?:prove|establish|show|imply|demonstrate|confirm|support|provide\s+evidence\s+of)"
    r"\b[^.!?]{0,90}\bcausal(?:ly|ity)?\b|\bno\s+(?:evidence\s+of\s+)?(?:a\s+)?causal(?:ity)?\b"
)
_CAUSAL_ASSERTION = re.compile(
    r"(?:证明|证实|确立|建立|确认|表明|说明|支持|意味着|显示|体现|揭示|存在|具有|有|是)"
    r"[^，。！？；]{0,22}因果"
)
_NEGATIVE_ZH = re.compile(r"不|未|无|难以|没有|缺乏|并非|无法|不足|否认|排除|避免")
_UP = re.compile(r"\b(?:increas(?:e|es|ed|ing)|ris(?:e|es|ing)|rose|higher|grew|growth)\b")
_DOWN = re.compile(
    r"\b(?:decreas(?:e|es|ed|ing)|declin(?:e|es|ed|ing)|"
    r"fell|fall(?:s|ing)?|reduc(?:e|es|ed|tion)|drop(?:s|ped)?|lower)\b"
)
_UP_ZH = re.compile(r"增大|增加|增长|上升|升高|提升|提高|高于|升至|涨至")
_DOWN_ZH = re.compile(r"减少|降低|下降|下跌|降至|跌至|缩减|减小|低于")
_UNCERTAIN = re.compile(r"\b(?:may|might|possibly|uncertain|potentially|inconclusive)\b")
_CERTAIN_ZH = re.compile(r"必然|一定会|确凿|肯定会|必定")
_QUALIFIED = re.compile(r"\b(?:never|not|no|neither|without|cannot|fail(?:s|ed)? to)\b|n['’]t\b")
_UPPER = re.compile(r"\b(?:at most|no more than|at or below)\b")
_LOWER = re.compile(r"\b(?:at least|no less than|at or above)\b")
_UPPER_ZH = re.compile(r"最多|至多|不超过|不大于|上限为|小于等于")
_LOWER_ZH = re.compile(r"最少|至少|不少于|不低于|下限为|大于等于")


def _opposed(source, target, up, down, up_zh, down_zh) -> bool:
    signs = bool(up.search(source)), bool(down.search(source))
    rendered = bool(up_zh.search(target)), bool(down_zh.search(target))
    return signs[0] != signs[1] and rendered == signs[::-1]


def _suspicious(source: str, target: str) -> bool:
    if _NEGATED_CAUSALITY.search(source):
        for clause in re.split(r"[。！？；，,;]", target):
            if _CAUSAL_ASSERTION.search(clause) and not _NEGATIVE_ZH.search(clause):
                return True
    if _opposed(source, target, _LOWER, _UPPER, _LOWER_ZH, _UPPER_ZH):
        return True
    if _QUALIFIED.search(source) or _NEGATIVE_ZH.search(target):
        return False
    if _UNCERTAIN.search(source) and _CERTAIN_ZH.search(target):
        return True
    return _opposed(source, target, _UP, _DOWN, _UP_ZH, _DOWN_ZH)


def needs_claim_review(source: str, translated: str) -> bool:
    """Flag clear reversals for inspection and abstain on ambiguous sentence alignment."""
    if not source or not translated:
        return False
    source = unicodedata.normalize("NFKC", source).casefold()
    target = unicodedata.normalize("NFKC", translated)
    en = [s for s in _SENTENCE.split(source) if s.strip()]
    zh = [s for s in _SENTENCE.split(target) if s.strip()]
    if len(en) == len(zh):
        return any(_suspicious(s, t) for s, t in zip(en, zh, strict=True))
    if len(en) == 1 or len(zh) == 1:
        return _suspicious(source, target)
    return False
