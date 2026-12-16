"""Извлечение кандидатов цен из диалогов Авито.

Поиск кандидатов отделён от их выбора. По умолчанию парсер обрабатывает
сообщения покупателя. При include_seller_messages=True он также обрабатывает
сообщения продавца и отмечает роль автора. Текст каждого кандидата сохраняется
без изменений и остаётся подстрокой исходного сообщения.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from rule_based import WORD_AMOUNT_RE, WORD_BARE_RE, parse_word_amount


NUMBER = r"(?:\d{1,3}(?:[ \u00a0\u202f.,'’ʼ]\d{3})+(?:[.,]\d{1,2})?(?!\d)|\d+(?:[.,]\d{1,2})?)"
UNIT = (
    r"(?:тысяч(?:а|и|у|е)?|тыс\.?|тыщ(?:а|и)?|миллиард(?:а|ов)?|млрд\.?|"
    r"мил(?:лион(?:а|ов)?|(?=\b))|млн\.?(?![а-яё])|(?<!\s)мл(?![а-яё])|лям(?:а|ов)?|"
    r"сот(?:ня|ни|ен|ку|ки)?|десят(?:ка|ки|ку|ок)?|т\.?\s*р\.?(?![а-яё])|"
    r"тр\.?(?![а-яё])|т\.?(?![а-яё])|руб(?:ль|ля|лей)?|р\.?(?![а-яё])|₽|к(?![а-яё]))"
)

CURRENCY = r"(?:руб(?:ль|ля|лей)?|р\.?(?![а-яё])|₽)"
PERIODIC_SUFFIX = r"(?:/\s*мес(?:яц(?:а|ев)?)?\.?|в\s+мес(?:яц(?:а|ев)?)?\.?|ежемесячно)"
COMPOUND_RE = re.compile(
    rf"(?P<lead>{NUMBER})\s*(?P<lead_unit>млн|миллион(?:а|ов)?|лям(?:а|ов)?|тыс\.?|тысяч(?:а|и|у|е)?)"
    rf"\s+(?P<tail>{NUMBER})(?:\s*(?P<tail_unit>тыс\.?|тысяч(?:а|и|у|е)?))?",
    re.IGNORECASE,
)
WORD_HUNDREDS = {
    "двухсот": 200, "трехсот": 300, "трёхсот": 300,
    "четырехсот": 400, "четырёхсот": 400,
    "пятисот": 500, "шестисот": 600, "семисот": 700,
    "восьмисот": 800, "девятисот": 900,
}
WORD_HUNDREDS_RE = re.compile(
    r"\b(?:" + "|".join(WORD_HUNDREDS) + r")\b",
    re.IGNORECASE,
)
NUMBER_RE = re.compile(NUMBER, re.IGNORECASE)
AMOUNT_RE = re.compile(
    rf"(?P<number>{NUMBER})(?:(?P<unit_gap>\s*)(?P<unit>{UNIT}))?"
    rf"(?:(?P<currency_gap>\s*)(?P<currency>{CURRENCY}))?"
    rf"(?:(?P<periodic_gap>\s*)(?P<periodic>{PERIODIC_SUFFIX}))?",
    re.IGNORECASE,
)
RANGE_RE = re.compile(
    rf"(?P<lower>{NUMBER})\s*(?:-|–|—|до)\s*(?P<upper>{NUMBER})"
    rf"(?:(?P<unit_gap>\s*)(?P<unit>{UNIT}))?"
    rf"(?:(?P<currency_gap>\s*)(?P<currency>{CURRENCY}))?"
    rf"(?:(?P<periodic_gap>\s*)(?P<periodic>{PERIODIC_SUFFIX}))?",
    re.IGNORECASE,
)

OFFER_RE = re.compile(
    r"\b(?:за|предлагаю|предложу|могу|готов\w*|готова|заберу|возьму|"
    r"куплю|приобрету|отдам|устроит|рассчитываю|интересу\w*|есть\s+сумма|"
    r"имею|на\s+руках|у\s+меня)\b",
    re.IGNORECASE,
)
LIMIT_RE = re.compile(
    r"\b(?:максимум|макс\.?|бюджет\w*|лимит\w*|потолок|предел\w*|"
    r"не\s+больше|не\s+более|только|всего|больше\s+нет|не\s+тяну|"
    r"не\s+могу\s+больше|крайн\w*\s+цена)\b",
    re.IGNORECASE,
)
PRICE_TOPIC_RE = re.compile(
    r"\b(?:цен[ауыые]|стоимост\w*|торг\w*|дорог\w*|дешев\w*|"
    r"скидк\w*|уступ\w*|сниз\w*|сумм\w*|бюджет\w*)\b",
    re.IGNORECASE,
)
NEGATIVE_RE = re.compile(
    r"\b(?:дорого|слишком\s+дорого|не\s+потяну|не\s+подходит|"
    r"не\s+устраивает|не\s+вариант|не\s+готов\w*|многовато|"
    r"завышен\w*|не\s+могу\s+себе|не\s+хват\w*)\b",
    re.IGNORECASE,
)
SEPARATE_COST_RE = re.compile(
    r"\b(?:доставк\w*|курьер\w*|скидк\w*|сброс\w*|доплат\w*|"
    r"взнос\w*|ежемесяч\w*|плат[её]ж\w*|предоплат\w*|"
    r"комисс\w*|залог\w*|аванс\w*|коммунал\w*|аренд\w*)\b",
    re.IGNORECASE,
)
IRRELEVANT_RE = re.compile(
    r"\b(?:телефон|номер|модель|артикул|серийн\w*|размер|диагонал\w*|"
    r"дюйм\w*|сантиметр\w*|миллиметр\w*|метр\w*|квадрат\w*|"
    r"площад\w*|этаж\w*|комнат\w*|год\w*|пробег\w*|километр\w*|"
    r"лошадин\w*|л\.с\.?|кубик\w*|литр\w*|мл|килограмм\w*|кг|"
    r"грамм\w*|гр|см|мм|рост|вес|uk|eu|us|штук?\w*|процент\w*|%|акб|"
    r"час\w*|минут\w*|"
    r"дата|врем\w*|числ\w*)\b",
    re.IGNORECASE,
)
SELLER_PRICE_PROMPT_RE = re.compile(
    r"(?:дешевле\s+это\s+сколько|какой\s+порядок\s+торга|"
    r"сколько\s+(?:готовы|можете|предложите|предложить)|"
    r"какую\s+сумму|какой\s+бюджет|ваше\s+предложение|"
    r"по\s+цене|на\s+сколько|сколько\s+дадите|"
    r"какая\s+(?:крайняя|последняя)\s+цена)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PriceCandidate:
    text: str
    value: float
    message_index: int
    start: int
    end: int
    kind: str
    unit_type: str
    has_currency: bool
    has_scale: bool
    message_text: str
    left_context: str
    right_context: str
    previous_seller_text: str
    next_seller_text: str
    is_buyer_message: bool = True


def _number_value(token: str) -> float | None:
    token = (token.replace("\u00a0", "").replace("\u202f", "")
             .replace(" ", "").replace("'", "").replace("’", "").replace("ʼ", ""))
    if not token:
        return None

    commas = token.count(",")
    dots = token.count(".")
    if commas and dots:
        last = max(token.rfind(","), token.rfind("."))
        tail = token[last + 1:]
        if len(tail) in (1, 2):
            integer = re.sub(r"[,.]", "", token[:last])
            normalized = integer + "." + tail
        else:
            normalized = re.sub(r"[,.]", "", token)
    elif commas or dots:
        sep = "," if commas else "."
        count = commas or dots
        tail = token.split(sep)[-1]
        if count > 1 or len(tail) == 3:
            normalized = token.replace(sep, "")
        else:
            normalized = token.replace(sep, ".")
    else:
        normalized = token

    try:
        return float(Decimal(normalized))
    except (InvalidOperation, ValueError):
        return None


def _unit_type(unit: str) -> str:
    unit = unit.lower().replace(".", "").replace(" ", "").strip()
    if not unit:
        return "none"
    if unit.startswith(("тыс", "тыщ")) or unit in {"к", "т", "тр"}:
        return "thousand"
    if unit.startswith(("млрд", "миллиард")):
        return "billion"
    if unit.startswith(("млн", "мл", "мил", "лям")):
        return "million"
    if unit.startswith("сот"):
        return "hundred"
    if unit.startswith("десят"):
        return "ten"
    if unit.startswith(("руб", "р")) or unit == "₽":
        return "ruble"
    return "other"


def _amount_value(fragment: str, forced_number: str | None = None,
                  forced_unit: str | None = None) -> float | None:
    number = forced_number
    unit = forced_unit or ""
    if number is None:
        match = NUMBER_RE.search(fragment)
        if match is None:
            word_value = parse_word_amount(fragment)
            if word_value is not None:
                return word_value
            normalized_word = fragment.strip().lower()
            return float(WORD_HUNDREDS[normalized_word]) if normalized_word in WORD_HUNDREDS else None
        number = match.group(0)
        suffix = fragment[match.end():]
        unit_match = re.search(UNIT, suffix, re.IGNORECASE)
        if unit_match:
            unit = unit_match.group(0)

    value = _number_value(number)
    if value is None:
        return None
    scale = _unit_type(unit)
    if scale == "thousand":
        value *= 1_000
    elif scale == "million":
        value *= 1_000_000
    elif scale == "billion":
        value *= 1_000_000_000
    elif scale == "hundred":
        value *= 100
    elif scale == "ten":
        value *= 10
    return value


def _buyer_messages(messages: Sequence[Mapping[str, Any]]) -> list[str]:
    return [
        str(message.get("text", ""))
        for message in messages
        if message.get("side") is False
    ]


def extract_price_candidates(
    payload: str | Sequence[Mapping[str, Any]],
    include_seller_messages: bool = False,
) -> list[PriceCandidate]:
    """Вернуть точные фрагменты цен из сообщений покупателей и, при необходимости, продавцов."""
    messages = json.loads(payload) if isinstance(payload, str) else payload
    if not isinstance(messages, Sequence):
        raise TypeError("payload must be a sequence of message objects")

    parsed_messages = [
        {
            "side": message.get("side"),
            "text": str(message.get("text", "")),
        }
        for message in messages
    ]
    previous_seller: list[str] = []
    next_seller: list[str] = []

    last = ""
    for message in parsed_messages:
        previous_seller.append(last)
        if message["side"] is True:
            last = message["text"]

    last = ""
    for message in reversed(parsed_messages):
        next_seller.append(last)
        if message["side"] is True:
            last = message["text"]
    next_seller.reverse()

    output: list[PriceCandidate] = []
    seen: set[tuple[int, int, int, str]] = set()

    def add(
        message_index: int,
        text: str,
        start: int,
        end: int,
        kind: str,
        value: float | None,
        unit: str = "",
        has_currency: bool = False,
        trim_terminal_dot: bool = True,
    ) -> None:
        if value is None or value <= 0 or start < 0 or end <= start:
            return
        message_text = parsed_messages[message_index]["text"]
        if end > len(message_text):
            return
        fragment = message_text[start:end]
        if not fragment or fragment != text:
            return
        key = (message_index, start, end, fragment)
        if key in seen:
            return
        seen.add(key)
        output.append(
            PriceCandidate(
                text=fragment,
                value=float(value),
                message_index=message_index,
                start=start,
                end=end,
                kind=kind,
                unit_type=_unit_type(unit),
                has_currency=bool(has_currency),
                has_scale=_unit_type(unit) in {
                    "thousand", "million", "billion", "hundred", "ten"
                },
                message_text=message_text,
                left_context=message_text[max(0, start - 70):start],
                right_context=message_text[end:min(len(message_text), end + 70)],
                previous_seller_text=previous_seller[message_index],
                next_seller_text=next_seller[message_index],
                is_buyer_message=parsed_messages[message_index]["side"] is False,
            )
        )
        # Добавляем вариант без последней точки: в разметке её часто опускают.
        if trim_terminal_dot and end - start > 1 and message_text[end - 1] == ".":
            add(
                message_index, message_text[start:end - 1],
                start, end - 1, kind + "_no_final_dot",
                value, unit=unit, has_currency=has_currency,
                trim_terminal_dot=False,
            )

    for message_index, message in enumerate(parsed_messages):
        is_buyer_message = message["side"] is False
        is_seller_message = message["side"] is True
        if not is_buyer_message and not (include_seller_messages and is_seller_message):
            continue
        text = message["text"]
        if not text.strip():
            continue

        # Составные сокращения: "1 млн 50" и "2 тыс 500".
        for match in COMPOUND_RE.finditer(text):
            lead = _number_value(match.group("lead"))
            tail = _number_value(match.group("tail"))
            lead_unit = match.group("lead_unit") or ""
            tail_unit = match.group("tail_unit") or ""
            lead_scale = _unit_type(lead_unit)
            tail_scale = _unit_type(tail_unit)
            if lead is None or tail is None:
                continue
            if lead_scale == "million":
                value = lead * 1_000_000 + tail * (1_000 if not tail_unit else 1_000)
            elif lead_scale == "thousand":
                value = lead * 1_000 + tail
            else:
                continue
            add(
                message_index, text[match.start():match.end()],
                match.start(), match.end(), "numeric_compound", value,
                unit=lead_unit,
            )

        # Разговорные суммы: "два пятьсот" -> 2 500, "три двести" -> 3 200.
        word_leads = {
            "один": 1, "одна": 1, "два": 2, "две": 2, "три": 3,
            "четыре": 4, "пять": 5, "шесть": 6, "семь": 7,
            "восемь": 8, "девять": 9,
        }
        word_hundred_values = {
            "сто": 100, "двести": 200, "триста": 300,
            "четыреста": 400, "пятьсот": 500, "шестьсот": 600,
            "семьсот": 700, "восемьсот": 800, "девятьсот": 900,
        }
        compound_word_re = re.compile(
            r"\b(?P<lead>" + "|".join(word_leads) + r")\s+"
            r"(?P<tail>" + "|".join(word_hundred_values) + r")\b"
            r"(?:\s+руб(?:ль|ля|лей)?)?",
            re.IGNORECASE,
        )
        compound_word_spans = []
        for match in compound_word_re.finditer(text):
            lead = word_leads[match.group("lead").lower()]
            tail = word_hundred_values[match.group("tail").lower()]
            compound_word_spans.append((match.start(), match.end()))
            add(
                message_index, match.group(0), match.start(), match.end(),
                "word_compound", float(lead * 1_000 + tail),
                unit="тыс",
                has_currency=bool(re.search(r"руб|₽", match.group(0), re.IGNORECASE)),
            )

        # Числительные в косвенных падежах: "трехсот", "пятисот" и другие.
        for match in WORD_HUNDREDS_RE.finditer(text):
            word = match.group(0).lower()
            add(
                message_index, match.group(0), match.start(), match.end(),
                "word_hundred_inflected", float(WORD_HUNDREDS[word]),
            )

        # Для диапазона сохраняем полную запись и верхнюю границу.
        for match in RANGE_RE.finditer(text):
            lower = match.group("lower")
            upper = match.group("upper")
            unit = match.group("unit") or ""
            currency = match.group("currency") or ""
            full_end = match.end()
            full_value = _amount_value(upper, forced_unit=unit)
            add(
                message_index, text[match.start():full_end],
                match.start(), full_end, "range_full", full_value,
                unit=unit, has_currency=bool(currency),
            )

            upper_start = match.start("upper")
            upper_end = match.end("upper")
            if unit:
                upper_end = match.end("unit")
            if currency:
                upper_end = match.end("currency")
            add(
                message_index, text[upper_start:upper_end],
                upper_start, upper_end, "range_upper",
                _amount_value(upper, forced_unit=unit),
                unit=unit, has_currency=bool(currency),
            )
            add(
                message_index, upper, upper_start, match.end("upper"),
                "range_upper_bare", _amount_value(upper),
            )

        # Числовые суммы: полная запись, число с разрядом и отдельное число.
        for match in AMOUNT_RE.finditer(text):
            number = match.group("number")
            unit = match.group("unit") or ""
            currency = match.group("currency") or ""
            full_end = match.end()
            value = _amount_value(number, forced_unit=unit)
            if value is None:
                continue

            add(
                message_index, text[match.start():full_end],
                match.start(), full_end, "numeric_full", value,
                unit=unit, has_currency=bool(currency or "р" in unit.lower() or _unit_type(unit) == "ruble"),
            )

            # Сохраняем знак препинания, если он входит в размеченный фрагмент.
            if full_end < len(text) and text[full_end] in ".,!?":
                punct_end = full_end + 1
                if punct_end == len(text) or text[punct_end].isspace() or text[punct_end] in ")]}":
                    add(
                        message_index, text[match.start():punct_end],
                        match.start(), punct_end, "numeric_full_punct", value,
                        unit=unit, has_currency=bool(currency or "р" in unit.lower() or _unit_type(unit) == "ruble"),
                    )

            if unit and _unit_type(unit) != "ruble":
                unit_end = match.end("unit")
                add(
                    message_index, text[match.start():unit_end],
                    match.start(), unit_end, "numeric_scaled", value,
                    unit=unit,
                )

            number_end = match.end("number")
            add(
                message_index, number, match.start(), number_end,
                "numeric_bare", _amount_value(number),
            )

        # Числительные и самостоятельные денежные обозначения.
        for pattern, kind in (
            (WORD_AMOUNT_RE, "word_amount"),
            (WORD_BARE_RE, "word_bare"),
        ):
            for match in pattern.finditer(text):
                if any(
                    match.start() < right and match.end() > left
                    for left, right in compound_word_spans
                ):
                    continue
                fragment = match.group(0)
                word_unit = ""
                if re.search(r"миллиард", fragment, re.IGNORECASE):
                    word_unit = "млрд"
                elif re.search(r"миллион|лям", fragment, re.IGNORECASE):
                    word_unit = "млн"
                elif re.search(r"тысяч|тыщ", fragment, re.IGNORECASE):
                    word_unit = "тыс"
                add(
                    message_index, fragment, match.start(), match.end(),
                    kind, parse_word_amount(fragment),
                    unit=word_unit,
                    has_currency=bool(re.search(r"руб|₽", fragment, re.IGNORECASE)),
                )

    return sorted(
        output,
        key=lambda item: (item.message_index, item.start, item.end, item.kind),
    )


def candidate_to_dict(candidate: PriceCandidate) -> dict[str, Any]:
    return asdict(candidate)


def heuristic_score(candidate: PriceCandidate, vertical: str) -> float:
    """Рассчитать прозрачную оценку кандидатов без обучения модели."""
    local = (
        candidate.left_context[-55:] + " " + candidate.text + " "
        + candidate.right_context[:55]
    )
    message = candidate.message_text
    previous_seller = candidate.previous_seller_text

    score = 0.0
    if candidate.kind == "range_full":
        score -= 1.5
    elif candidate.kind.startswith("range_upper"):
        score += 0.5
    if OFFER_RE.search(local):
        score += 3.0
    if LIMIT_RE.search(local):
        score += 3.0
    if PRICE_TOPIC_RE.search(local):
        score += 1.0
    if SELLER_PRICE_PROMPT_RE.search(previous_seller):
        score += 1.5

    compact = re.sub(r"[^\w]+", "", message, flags=re.UNICODE)
    compact_without_candidate = re.sub(
        r"[^\w]+", "", message[:candidate.start] + " " + message[candidate.end:],
        flags=re.UNICODE,
    )
    if not compact_without_candidate or len(compact_without_candidate) <= 3:
        score += 2.0

    if candidate.has_currency:
        score += 1.0
    if candidate.has_scale:
        score += 1.0

    if NEGATIVE_RE.search(local):
        score -= 4.0
    if SEPARATE_COST_RE.search(local):
        score -= 3.0

    # Даты и время не рассматриваются как цена.
    if re.search(r"\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?\b|\b\d{1,2}:\d{2}\b", message):
        token = candidate.text.strip()
        if re.fullmatch(r"\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?|\d{1,2}:\d{2}", token):
            score -= 6.0

    if IRRELEVANT_RE.search(local):
        score -= 2.0

    # Исключения для отдельных категорий.
    vertical_exclusions = {
        "Goods": r"\b(?:размер|диагонал\w*|дюйм\w*|модель|артикул|гб|gb|тб|tb)\b",
        "Transport": r"\b(?:год|пробег|км|л\.с|лошадин\w*|кубик\w*|литр\w*)\b",
        "Realty": r"\b(?:м²|кв\.?\s*м|площад\w*|этаж\w*|комнат\w*|сотк\w*)\b",
        "Services": r"\b(?:час\w*|минут\w*|дата|врем\w*)\b",
    }
    pattern = vertical_exclusions.get(vertical)
    if pattern and re.search(pattern, local, re.IGNORECASE):
        score -= 2.5

    # Число может быть артикулом или обозначением модели, а не ценой.
    before = candidate.left_context[-18:].lower()
    if re.search(r"(?:cx|mk|iphone|samsung|galaxy|thinkpad|gtx|rtx)\s*$", before):
        score -= 5.0

    return score


def predict_without_training(
    payload: str | Sequence[Mapping[str, Any]],
    vertical: str,
    min_score: float = 3.0,
) -> str:
    """Выбрать точный фрагмент сообщения покупателя по набору правил."""
    candidates = extract_price_candidates(payload)
    eligible = [
        candidate
        for candidate in candidates
        if heuristic_score(candidate, vertical) >= min_score
    ]
    if not eligible:
        return "NONE"

    best = max(
        eligible,
        key=lambda item: (
            item.value,
            heuristic_score(item, vertical),
            item.message_index,
            -item.start,
        ),
    )
    return best.text
