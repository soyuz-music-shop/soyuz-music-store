"""Store display formats. Pure, read-time classification of a single effective card."""

import re
from collections import Counter

# Exact seller identifiers, including suffixes. These older editions have no
# usable carrier in the title; never extrapolate from a barcode prefix.
LEGACY = {
    "4607141680670S": "2CD+DVD",
    "4607141680632S": "2CD+DVD",
    "4607141680588GE": "CD+DVD",
    "4607141680830S": "CD+DVD",
    "4607141680748S": "CD+DVD",
    "4607141680977S": "CD+DVD",
    "4607141681059": "2CD+DVD Box Set",
    "4607141680717S": "2CD+DVD",
    "4607141680939GM": "2CD+DVD",
    "4607141680885S": "2CD+DVD",
    "4607141680861GM": "2CD+DVD Box Set",
    "4607141681127": "2CD+DVD Box Set",
}
BOOK = re.compile(r"\(\s*(?:книга|печатная книга|book)(?:\s*[,/][^()]*)?\)\s*$", re.I)
BOX = re.compile(r"(?:\bbox|(?<=dvd)box|(?<=cd)box|(?<=lp)box|\bбокс)[\s‐‑–—-]*(?:set|сет)\b", re.I)
TOKEN = re.compile(
    r"(?<![а-яa-z0-9])(?:(\d{1,2})\s*(?:[xх×*]\s*)?)?"
    r"(lp|s?[cс][dд]|dvd|двд|blu[ ‑-]?ray|bd|mc|cassette|(?:аудио)?кассета)"
    r"(?=$|[^а-яa-z0-9]|box|digi|jewel)",
    re.I,
)
LABELS = {
    "LP": "Виниловая пластинка",
    "CD": "Компакт-диск",
    "MC": "Аудиокассета",
    "DVD": "DVD",
    "Blu-ray": "Blu-ray",
    "Книга": "Книга",
}
CATEGORIES = {
    "LP": "vinyl",
    "CD": "cd",
    "MC": "tape",
    "DVD": "movie",
    "Blu-ray": "movie",
    "Книга": "book",
}
KEYS = (
    "name",
    "media",
    "type_id",
    "description_category_id",
    "type_name",
    "packaging",
    "media_qty",
    "edition",
    "composition",
    "complectation",
    "specs",
)


def counts(text):
    # Repeated format aliases (e.g. CD/компакт-диск/CD) do not add units.
    result = Counter()
    last = 0
    for match in TOKEN.finditer(text):
        n, key = match.groups()
        key = key.lower().replace("двд", "dvd").replace("с", "c").replace("д", "d")
        label = (
            "LP"
            if key == "lp"
            else (
                "CD"
                if key in ("cd", "sacd")
                else "DVD" if key == "dvd" else "Blu-ray" if key.startswith(("bl", "bd")) else "MC"
            )
        )
        if last and "+" in text[last : match.start()] and "/" not in text[last : match.start()]:
            result[label] += int(n or 1)
        else:
            result[label] = max(result[label], int(n or 1))
        last = match.end()
    return result


def resolve(ean, card):
    specs = card.get("specs")
    specs = specs if isinstance(specs, dict) else {}
    name = str(card.get("name") or "").strip()
    media = str(card.get("media") or "").strip()
    kind = str(card.get("type_id") or "")
    type_name = str(card.get("type_name") or "").strip().casefold()
    packaging = " ".join(
        str(v or "") for v in (card.get("packaging"), specs.get("Упаковка"), specs.get("9303"))
    )
    explicit = bool(
        BOX.search(packaging) or "96516452" in packaging or BOX.search(str(card.get("edition") or ""))
    )
    book = (
        kind == "971445087"
        or type_name in ("книга", "печатная книга")
        or media.casefold() in ("книга", "печатная книга")
        or "печатная книга" in str(specs.get("Тип книги") or specs.get("9236") or "").casefold()
    )
    if book or (kind not in ("971888493", "392547272") and BOOK.search(name)):
        return "book", "Книга", explicit

    # Format text, not the artist or prose description. Unbracketed final suffixes
    # are supported for old products without a separate Ozon carrier.
    fmt = " / ".join(re.findall(r"[(\[]([^()\[\]]+)[)\]]", name))
    tail = re.search(
        r"(?:^|\s)(\d*\s*(?:LP|CD|DVD|MC|Blu-ray|SACD)(?:\s*\+\s*\d*\s*(?:LP|CD|DVD|MC|Blu-ray))*)$",
        name,
        re.I,
    )
    if tail:
        fmt += " / " + tail[1]
    legacy = LEGACY.get(str(ean), "") if not counts(fmt) and media in ("", "DVD") else ""
    if str(ean) == "0050087368739" and "MC/Аудиокассета" in name and "CD/Компакт-диск" in name:
        fmt = "MC"
    composition = " ".join(
        str(v or "")
        for v in (
            card.get("composition"),
            card.get("complectation"),
            specs.get("Комплектация"),
            specs.get("4384"),
            specs.get("Тип носителя"),
            specs.get("9300"),
        )
    )
    parts = counts(fmt) | counts(composition) | counts(legacy)
    if not parts and re.fullmatch(r"(?i)музыкальный диск", media):
        media = ""
    for token, label in [("компакт-диск", "CD"), ("виниловая пластинка", "LP")]:
        if token in composition.casefold():
            parts[label] = max(parts[label], 1)
    if kind == "971888493" or type_name in ("виниловая пластинка", "пластинка виниловая"):
        parts["LP"] = max(parts["LP"], 1)
    if "LP" not in parts and re.search(r"(?i)(?:^|[+])\s*(?:винил|vinyl)", fmt):
        parts["LP"] = 1
    if media in ("Виниловая пластинка", "Vinyl", "LP"):
        parts["LP"] = max(parts["LP"], 1)
    media_parts = counts(media)
    if len(media_parts) > 1:
        parts |= media_parts
    if not parts:
        parts = media_parts
        source = (fmt + " " + media).casefold() if not parts else ""
        for token, key in [("винил", "LP"), ("vinyl", "LP"), ("компакт-диск", "CD"), ("кассет", "MC")]:
            if token in source:
                parts[key] = 1
                break
    # Shadow cards/service.py: mixed vinyl or 4+ carriers, not any mixed set.
    total = sum(parts.values())
    qty = str(card.get("media_qty") or specs.get("Количество носителей, шт.") or specs.get("4311") or "")
    number = re.fullmatch(r"\s*(\d{1,3})(?:[.,]0+)?\s*(?:шт\.?)?\s*", qty, re.I)
    if number:
        total = max(total, int(number[1]))
    box = (
        explicit
        or bool(BOX.search(name + " " + legacy + " " + composition))
        or total >= 4
        or ("LP" in parts and len(parts) > 1)
    )
    keys = [key for key in LABELS if key in parts]
    return (CATEGORIES[keys[0]] if keys else "other"), " + ".join(keys), box
