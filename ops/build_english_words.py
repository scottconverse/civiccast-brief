"""Build the English word lists used by the sentence-opener name check.

Run with the SCOWL/Hunspell en_US dictionary files:

    python ops/build_english_words.py en_US.dic en_US.aff \
        src/civiccast_brief/script/data/english_words.txt
"""

from __future__ import annotations

import argparse
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Kind = Literal["PFX", "SFX"]


@dataclass(frozen=True)
class AffixRule:
    kind: Kind
    flag: str
    strip: str
    add: str
    condition: re.Pattern[str]
    cross_product: bool


def _is_affix_header(fields: list[str]) -> bool:
    return (
        len(fields) == 4
        and fields[0] in {"PFX", "SFX"}
        and fields[2] in {"Y", "N"}
        and fields[3].isdigit()
    )


def _load_rules(path: Path) -> list[AffixRule]:
    lines = path.read_text(encoding="utf-8").splitlines()
    cross_product: dict[tuple[str, str], bool] = {}
    for line in lines:
        fields = line.split()
        if _is_affix_header(fields):
            cross_product[(fields[0], fields[1])] = fields[2] == "Y"

    rules: list[AffixRule] = []
    for line in lines:
        fields = line.split()
        if len(fields) < 4 or fields[0] not in {"PFX", "SFX"} or _is_affix_header(fields):
            continue
        kind: Kind = "PFX" if fields[0] == "PFX" else "SFX"
        flag = fields[1]
        strip = "" if fields[2] == "0" else fields[2]
        add_field = fields[3]
        add = "" if add_field == "0" else add_field.split("/", 1)[0]
        condition = fields[4] if len(fields) > 4 else "."
        pattern = f"^(?:{condition})" if kind == "PFX" else f"(?:{condition})$"
        rules.append(
            AffixRule(
                kind=kind,
                flag=flag,
                strip=strip,
                add=add,
                condition=re.compile(pattern),
                cross_product=cross_product.get((kind, flag), False),
            )
        )
    return rules


def _matches(rule: AffixRule, stem: str) -> bool:
    if rule.kind == "PFX":
        return rule.condition.match(stem) is not None and stem.startswith(rule.strip)
    return rule.condition.search(stem) is not None and stem.endswith(rule.strip)


def _prefix(stem: str, rule: AffixRule) -> str:
    return rule.add + stem[len(rule.strip) :]


def _suffix(stem: str, rule: AffixRule) -> str:
    body = stem if not rule.strip else stem[: -len(rule.strip)]
    return body + rule.add


def _prefix_and_suffix(stem: str, prefix: AffixRule, suffix: AffixRule) -> str | None:
    start = len(prefix.strip)
    end = len(stem) - len(suffix.strip) if suffix.strip else len(stem)
    if start > end:
        return None
    return prefix.add + stem[start:end] + suffix.add


def _expanded_forms(
    stem: str, flags: str, rules_by_flag: dict[tuple[Kind, str], list[AffixRule]]
) -> set[str]:
    forms = {stem}
    prefixes: list[AffixRule] = []
    suffixes: list[AffixRule] = []
    for flag in dict.fromkeys(flags):
        for rule in rules_by_flag.get(("PFX", flag), ()):
            if _matches(rule, stem):
                prefixes.append(rule)
        for rule in rules_by_flag.get(("SFX", flag), ()):
            if _matches(rule, stem):
                suffixes.append(rule)

    for prefix in prefixes:
        forms.add(_prefix(stem, prefix))
    for suffix in suffixes:
        forms.add(_suffix(stem, suffix))
        for prefix in prefixes:
            if not (prefix.cross_product and suffix.cross_product):
                continue
            combined = _prefix_and_suffix(stem, prefix, suffix)
            if combined is not None:
                forms.add(combined)
    return forms


def build_word_lists(dic_path: Path, aff_path: Path) -> tuple[set[str], set[str]]:
    """Return the sorted-set inputs for ordinary and proper stem expansions."""
    rules_by_flag: dict[tuple[Kind, str], list[AffixRule]] = defaultdict(list)
    for rule in _load_rules(aff_path):
        rules_by_flag[(rule.kind, rule.flag)].append(rule)

    ordinary: set[str] = set()
    proper: set[str] = set()
    lines = dic_path.read_text(encoding="utf-8").splitlines()
    for line in lines[1:]:
        if not line or line.startswith("#"):
            continue
        stem, separator, flags = line.partition("/")
        if not separator:
            flags = ""
        first = stem[:1]
        if first.islower():
            target = ordinary
        elif first.isupper():
            target = proper
        else:
            continue
        target.update(form.lower() for form in _expanded_forms(stem, flags, rules_by_flag))
    return ordinary, proper


def write_word_lists(dic_path: Path, aff_path: Path, output_path: Path) -> None:
    ordinary, proper = build_word_lists(dic_path, aff_path)
    lines = ["ORDINARY", *sorted(ordinary), "PROPER", *sorted(proper)]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dic", type=Path, help="path to the Hunspell en_US .dic file")
    parser.add_argument("aff", type=Path, help="path to the Hunspell en_US .aff file")
    parser.add_argument("output", type=Path, help="path for the generated word-list file")
    args = parser.parse_args()
    write_word_lists(args.dic, args.aff, args.output)


if __name__ == "__main__":
    main()
