"""Базовое извлечение предложенной покупателем цены по правилам."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence


NUMBER = r"(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
UNIT = (
    r"(?:тыс(?:яч(?:а|и|у|е)?|\.?)?|тыщ(?:а|и)?|млн|миллион(?:а|ов)?|"
    r"млрд|миллиард(?:а|ов)?|лям(?:а|ов)?|сот(?:ня|ни|ен|ку|ки)?|"
    r"десятка|руб(?:ль|ля|лей)?|р\.?|₽|к(?!\w))"
)
CURRENCY_SUFFIX = r"(?:\s*(?:руб(?:ль|ля|лей)?|р\.?|₽))?"

RANGE_RE = re.compile(
    rf"(?P<lower>{NUMBER})\s*(?:-|–|—|до)\s*(?P<upper>{NUMBER})"
    rf"\s*(?P<unit>{UNIT})?{CURRENCY_SUFFIX}",
    re.IGNORECASE,
)
EXPLICIT_AMOUNT_RE = re.compile(
    rf"(?P<number>{NUMBER})\s*(?P<unit>{UNIT}){CURRENCY_SUFFIX}",
    re.IGNORECASE,
)
BARE_AMOUNT_RE = re.compile(rf"(?P<number>{NUMBER})")

NUMBER_WORDS = (
    "ноль", "один", "одна", "одно", "одну", "одного", "одной",
    "два", "две", "двух", "три", "трех", "трёх", "четыре",
    "четырех", "четырёх", "пять", "шесть", "семь", "восемь",
    "девять", "десять", "одиннадцать", "двенадцать", "тринадцать",
    "четырнадцать", "пятнадцать", "шестнадцать", "семнадцать",
    "восемнадцать", "девятнадцать", "двадцать", "тридцать",
    "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят",
    "девяносто", "сто", "двести", "триста", "четыреста", "пятьсот",
    "шестьсот", "семьсот", "восемьсот", "девятьсот", "полтора", "полторы",
)
MONEY_WORDS = (
    "тысяча", "тысячи", "тысяч", "тыщи", "тыща", "сотня", "сотни",
    "сотен", "сотку", "сотка", "сотки", "миллион", "миллиона",
    "миллионов", "лям", "ляма", "лямов", "миллиард", "миллиарда",
    "миллиардов", "рубль", "рубля", "рублей", "полтинник",
    "полтинника", "десятка", "десятку",
)
WORD_AMOUNT_RE = re.compile(
    r"\b(?:(?:" + "|".join(NUMBER_WORDS) + r")\s+){0,4}"
    r"(?:" + "|".join(MONEY_WORDS) + r")\b"
    r"(?:\s+руб(?:ль|ля|лей)?)?",
    re.IGNORECASE,
)
WORD_BARE_RE = re.compile(r"\b(?:" + "|".join(NUMBER_WORDS) + r")\b", re.IGNORECASE)

POSITIVE_CONTEXT_RE = re.compile(
    r"\b(?:за|до|максимум|макс\.?|не\s+больше|не\s+более|бюджет\w*|"
    r"лимит\w*|потолок|предел\w*|готов\w*|могу|предлагаю|рассчитываю|"
    r"на\s+руках|у\s+меня|устроит|заберу|возьму|куплю|приобр[её]ту|"
    r"моя\s+цена|моя\s+сумма|имею)\b",
    re.IGNORECASE,
)
REJECTED_RE = re.compile(
    r"\b(?:дорого|слишком\s+дорого|не\s+потяну|не\s+подходит|"
    r"не\s+устраивает|не\s+вариант|не\s+готов\w*|многовато|завышен\w*)\b",
    re.IGNORECASE,
)
SEPARATE_COST_RE = re.compile(
    r"(?:скидк\w*|сброс\w*|уступ\w*|доставк\w*|курьер\w*|доплат\w*|"
    r"обмен\w*|взнос\w*|ежемесяч\w*|плат[её]ж\w*|предоплат\w*|"
    r"комисс\w*|залог\w*|аванс\w*)",
    re.IGNORECASE,
)

WORD_VALUES = {
    "ноль": 0, "один": 1, "одна": 1, "одно": 1, "одну": 1,
    "одного": 1, "одной": 1, "два": 2, "две": 2, "двух": 2,
    "три": 3, "трех": 3, "трёх": 3, "четыре": 4, "четырех": 4,
    "четырёх": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8,
    "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12,
    "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15,
    "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18,
    "девятнадцать": 19, "двадцать": 20, "тридцать": 30, "сорок": 40,
    "пятьдесят": 50, "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80,
    "девяносто": 90, "сто": 100, "двести": 200, "триста": 300,
    "четыреста": 400, "пятьсот": 500, "шестьсот": 600, "семьсот": 700,
    "восемьсот": 800, "девятьсот": 900, "полтора": 1.5, "полторы": 1.5,
}
WORD_SCALES = {
    "тысяча": 1_000, "тысячи": 1_000, "тысяч": 1_000, "тыщи": 1_000,
    "тыща": 1_000, "сотня": 100, "сотни": 100, "сотен": 100,
    "сотку": 100, "сотка": 100, "сотки": 100, "миллион": 1_000_000,
    "миллиона": 1_000_000, "миллионов": 1_000_000, "лям": 1_000_000,
    "ляма": 1_000_000, "лямов": 1_000_000, "миллиард": 1_000_000_000,
    "миллиарда": 1_000_000_000, "миллиардов": 1_000_000_000,
    "рубль": 1, "рубля": 1, "рублей": 1, "полтинник": 50_000,
    "полтинника": 50_000, "десятка": 10, "десятку": 10,
}


@dataclass(frozen=True)
class PriceCandidate:
    text: str
    value: float
    message_index: int
    start: int
    end: int
    evidence: str
    score: int


def _decimal(token: str) -> Decimal:
    token = token.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    try:
        return Decimal(token.replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid numeric token: {token!r}") from exc


def parse_numeric_amount(text: str) -> float | None:
    """Преобразовать числовую запись цены для сравнения, не меняя исходный текст."""
    match = re.search(rf"(?P<number>{NUMBER})\s*(?P<unit>{UNIT})?", text, re.IGNORECASE)
    if not match:
        return None

    value = _decimal(match.group("number"))
    unit = (match.group("unit") or "").lower().replace(".", "")
    if unit.startswith(("тыс", "тыщ")) or unit == "к":
        value *= 1_000
    elif unit.startswith(("млн", "миллион", "лям")):
        value *= 1_000_000
    elif unit.startswith(("млрд", "миллиард")):
        value *= 1_000_000_000
    elif unit.startswith("сот"):
        value *= 100
    elif unit.startswith("десят"):
        value *= 10
    return float(value)


def parse_word_amount(text: str) -> float | None:
    """Преобразовать распространённые числительные и денежные обозначения."""
    tokens = re.findall(r"[а-яё]+", text.lower())
    total = 0.0
    current = 0.0
    seen_number = False

    for token in tokens:
        if token in WORD_VALUES:
            current += WORD_VALUES[token]
            seen_number = True
        elif token in WORD_SCALES:
            scale = WORD_SCALES[token]
            if token in {"полтинник", "полтинника", "десятка", "десятку"}:
                total += scale
                seen_number = True
            elif scale >= 100:
                total += (current if current else 1.0) * scale
                current = 0.0
                seen_number = True
            elif not seen_number:
                return None

    value = total + current
    return value if seen_number else None


def _has_positive_context(text: str, start: int, end: int) -> tuple[bool, str]:
    context = f"{text[max(0, start - 45):start]} {text[end:min(len(text), end + 35)]}"
    match = POSITIVE_CONTEXT_RE.search(context)
    return (True, match.group(0).lower()) if match else (False, "")


def _is_standalone_amount(text: str, start: int, end: int) -> bool:
    """Проверить, состоит ли короткий ответ покупателя только из суммы."""
    remainder = text[:start] + " " + text[end:]
    remainder = re.sub(r"[^\w]+", " ", remainder, flags=re.UNICODE).strip()
    return not remainder


def _is_rejected(text: str, end: int) -> bool:
    tail = text[end:min(len(text), end + 32)]
    tail = re.split(r"[,;.!?\n]", tail, maxsplit=1)[0]
    return bool(REJECTED_RE.search(tail))


def _is_separate_cost(text: str, start: int, end: int) -> bool:
    left = text[max(0, start - 28):start]
    right = text[end:min(len(text), end + 24)]

    # Сумма может относиться к расходам, если перед ней указано "доставка",
    # "скидка", "доплата" и похожее слово.
    if re.search(
        r"(?:скидк\w*|сброс\w*|уступ\w*|доставк\w*|курьер\w*|"
        r"доплат\w*|обмен\w*|взнос\w*|ежемесяч\w*|плат[её]ж\w*|"
        r"предоплат\w*|комисс\w*|залог\w*|аванс\w*)"
        r"(?:\s+\w+){0,2}\s*$",
        left,
        re.IGNORECASE,
    ):
        return True

    # То же правило действует, если назначение суммы указано после неё.
    if re.match(
        r"\s*(?:руб(?:ль|ля|лей)?\s+)?(?:за\s+)?"
        r"(?:доставк\w*|курьер\w*|скидк\w*|доплат\w*|обмен\w*)",
        right,
        re.IGNORECASE,
    ):
        return True
    return False


def _make_candidate(
    text: str,
    start: int,
    end: int,
    message_index: int,
    evidence: str,
    value: float | None = None,
) -> PriceCandidate | None:
    fragment = text[start:end].strip()
    has_context, cue = _has_positive_context(text, start, end)
    standalone = _is_standalone_amount(text, start, end)
    if not fragment or (not has_context and not standalone):
        return None
    date_time_patterns = (
        r"\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?\b",
        r"\b\d{1,2}:\d{2}\b",
    )
    for pattern in date_time_patterns:
        if any(match.start() <= start and match.end() >= end for match in re.finditer(pattern, text)):
            return None
    if _is_rejected(text, end) or _is_separate_cost(text, start, end):
        return None

    parsed = value
    if parsed is None:
        parsed = parse_numeric_amount(fragment)
    if parsed is None:
        parsed = parse_word_amount(fragment)
    if parsed is None or parsed <= 0:
        return None

    score = 2 + int(evidence in {"explicit_amount", "word_amount"})
    if evidence == "range_upper":
        score += 2
    if cue in {"максимум", "бюджет", "до", "не больше", "не более", "потолок"}:
        score += 1

    return PriceCandidate(fragment, float(parsed), message_index, start, end, evidence, score)


def extract_buyer_candidates(
    payload: str | Sequence[Mapping[str, Any]],
) -> list[PriceCandidate]:
    """Извлечь подходящие кандидаты из сообщений покупателя (side == false)."""
    messages = json.loads(payload) if isinstance(payload, str) else payload
    if not isinstance(messages, Sequence):
        raise TypeError("payload must be a sequence of message objects")

    candidates: list[PriceCandidate] = []
    for message_index, message in enumerate(messages):
        if message.get("side") is not False:
            continue
        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            continue

        occupied: list[tuple[int, int]] = []

        for match in RANGE_RE.finditer(text):
            start = match.start("upper")
            end = match.end("unit") if match.group("unit") else match.end("upper")
            suffix = re.match(CURRENCY_SUFFIX, text[end:])
            if suffix:
                end += suffix.end()
            candidate = _make_candidate(
                text, start, end, message_index, "range_upper",
                value=parse_numeric_amount(text[start:end]),
            )
            if candidate:
                candidates.append(candidate)
                occupied.append((match.start(), match.end()))

        for pattern, evidence in (
            (EXPLICIT_AMOUNT_RE, "explicit_amount"),
            (WORD_AMOUNT_RE, "word_amount"),
            (BARE_AMOUNT_RE, "bare_amount"),
            (WORD_BARE_RE, "word_amount"),
        ):
            for match in pattern.finditer(text):
                if any(match.start() < right and match.end() > left for left, right in occupied):
                    continue
                candidate = _make_candidate(
                    text, match.start(), match.end(), message_index, evidence
                )
                if candidate:
                    candidates.append(candidate)
                    occupied.append((match.start(), match.end()))

    return sorted(candidates, key=lambda item: (item.message_index, item.start))


def predict_price(payload: str | Sequence[Mapping[str, Any]]) -> str:
    """Вернуть наибольшую подходящую цену в исходной записи."""
    candidates = extract_buyer_candidates(payload)
    if not candidates:
        return "NONE"

    best = max(
        candidates,
        key=lambda item: (item.value, item.message_index, item.score, item.start),
    )
    return best.text


def candidates_as_dicts(
    payload: str | Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Вернуть кандидаты в виде словарей для табличного анализа."""
    return [asdict(candidate) for candidate in extract_buyer_candidates(payload)]
