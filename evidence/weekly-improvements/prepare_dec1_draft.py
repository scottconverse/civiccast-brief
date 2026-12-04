"""Reproduce the local editorial correction from the source recording's transcript.

Usage: python prepare_dec1_draft.py SOURCE_MEETING_DIRECTORY
Writes only beside this script. Does not stage, publish, or modify the source run.
This is a bounded evidence artifact, not a new automatic reporting pipeline.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from civiccast_brief.article.writer import (
    Article,
    Paragraph,
    Section,
    caption_windows,
    check_article,
    load_documents,
    save_article,
)
from civiccast_brief.meeting.transcript import from_json, hms
from civiccast_brief.script.recap import Claim, Recap, save_recap


def main(source: Path) -> None:
    out = Path(__file__).resolve().parent / "dec1-draft"
    out.mkdir(exist_ok=True)
    transcript_path = source / "transcript.json"
    segments = from_json(json.loads(transcript_path.read_text(encoding="utf-8")))
    pages = load_documents(source / "documents.json")
    claims: list[Claim] = []
    source_rows = []

    def fact(topic: str, start: int, end: int) -> str:
        selected = [s for s in segments if start - 1 <= s.start <= end + 1]
        assert selected, (start, end)
        claim_id = f"c{len(claims) + 1:02}"
        quote = " ".join(s.text for s in selected)
        claims.append(Claim(claim_id, topic, quote, hms(selected[0].start), quote))
        source_rows.append(
            {
                "claim_id": claim_id,
                "start": selected[0].start,
                "end": selected[-1].end,
                "quote": quote,
            }
        )
        return claim_id

    def paragraph(
        topic: str, text: str, ranges: list[tuple[int, int]], page_ids: tuple[str, ...] = ()
    ) -> Paragraph:
        # Separate motion and result citations keep a vote's outcome directly reachable.
        ids = tuple(fact(topic, a, b) for a, b in ranges)
        return Paragraph(text, ids, page_ids)

    sections = (
        Section(
            None,
            (
                paragraph(
                    "2027 budget adoption",
                    "The Longmont City Council adopted the 2027 city budget and appropriations "
                    "on second reading Dec. 1, 2026. Both votes were unanimous; Mayor Pro Tem "
                    "McCoy was absent during this block.",
                    [(4901, 4956), (5025, 5059), (5061, 5082)],
                    ("d1p4", "d1p5"),
                ),
            ),
        ),
        Section(
            "Solid-waste rates",
            (
                paragraph(
                    "Solid-waste rates first reading",
                    "Council advanced solid-waste collection rate ordinance O-2026-90 on "
                    "first reading as amended, 5–2. The "
                    "second reading and public hearing are scheduled for Dec. 15.",
                    [(9923, 10026), (4501, 4509)],
                    ("d1p3",),
                ),
                paragraph(
                    "Additional containers amendment",
                    "An amendment requiring a single container when it can accommodate "
                    "the requested volume carried unanimously.",
                    [(8618, 8641), (8710, 8718)],
                ),
                paragraph(
                    "Compost subsidy sunset rejected",
                    "A proposed Dec. 31, 2028 sunset for the compost subsidy failed 2–5.",
                    [(8899, 8916), (9280, 9299)],
                ),
                paragraph(
                    "Compost subsidy evaluation",
                    "Council separately directed staff to return by Sept. 30, 2028 with "
                    "an evaluation of the compost subsidy, including participation, waste "
                    "diversion, contamination, financial impacts and distributional impacts. "
                    "That direction passed 5–2, with McCoy and Prieto opposed.",
                    [(9575, 9607), (9887, 9901)],
                ),
            ),
        ),
        Section(
            "Housing discussion postponed",
            (
                paragraph(
                    "Housing postponement",
                    "Council postponed the housing needs assessment and the zero reading on "
                    "allowing single-family attached dwellings in the R-SF zoning district "
                    "to Dec. 15. The vote was 6–1, with Popkin opposed. Neither item was "
                    "adopted at this meeting.",
                    [(13219, 13240), (13627, 13645)],
                    ("d1p5",),
                ),
            ),
        ),
        Section(
            "Floodplain rules",
            (
                paragraph(
                    "Floodplain first reading",
                    "Council unanimously advanced floodplain ordinance O-2026-89 on first "
                    "reading with direction to work with the community engagement team to "
                    "communicate with residents living in the floodway once identified. "
                    "The second reading and public hearing are Dec. 15.",
                    [(8011, 8069), (8351, 8365), (4501, 4509)],
                    ("d1p3",),
                ),
            ),
        ),
        Section(
            "Airport leases and donation",
            (
                paragraph(
                    "Airport first reading and donation",
                    "Council unanimously advanced O-2026-91 on first reading, authorizing "
                    "three leases with RabeAir1 at Vance Brand Municipal Airport, for a "
                    "Dec. 15 second reading. A separate unanimous vote adopted R-2026-90, "
                    "approving Elite Aviation's donation of its airport building and "
                    "underground fuel tank.",
                    [(10616, 10650), (13031, 13074)],
                    ("d1p3", "d1p4"),
                ),
            ),
        ),
        Section(
            "New city flag",
            (
                paragraph(
                    "Flag adoption",
                    "Council adopted the Winkler design as Longmont's new city flag, 5–1, "
                    "with Popkin opposed and the Mayor Pro Tem absent.",
                    [(1802, 1812), (2361, 2387)],
                ),
            ),
        ),
        Section(
            "Also on the agenda",
            (
                paragraph(
                    "Standards and electrical code adoption",
                    "Council unanimously adopted updated public improvement design "
                    "standards and construction specifications and the 2026 National "
                    "Electrical Code. McCoy was absent.",
                    [(4751, 4764), (4818, 4838), (4843, 4896)],
                    ("d1p4",),
                ),
                paragraph(
                    "Utility billing fund amendment",
                    "Council unanimously adopted the Utility Billing Customer Information "
                    "System Fund amendment, with McCoy absent.",
                    [(4919, 4934), (5001, 5020)],
                    ("d1p4",),
                ),
                paragraph(
                    "Pension plans and massage background checks",
                    "Council unanimously adopted amendments to the Old Hire police and "
                    "fire pension plans and a background check requirement for owners, "
                    "operators and employees of massage facilities. McCoy was absent.",
                    [(5085, 5135), (5141, 5212)],
                    ("d1p5",),
                ),
                paragraph(
                    "Consent agreements and pay plan",
                    "The consent agenda, excluding items D, E, F and J, passed "
                    "unanimously with McCoy absent. It included the PEG access television "
                    "services contract, the Carnegie Library Building lease to Longmont "
                    "Public Media, 2027 financial policies and employee classification "
                    "and pay plan, and the Briarwood Apartments acquisition agreement.",
                    [(4588, 4656), (4695, 4734)],
                    ("d1p3", "d1p4"),
                ),
                paragraph(
                    "General improvement district budget",
                    "Meeting as the board of Longmont General Improvement District No. 1, "
                    "council unanimously adopted the district's 2027 budget.",
                    [(13140, 13189)],
                    ("d1p5",),
                ),
            ),
        ),
    )
    recap = Recap("Longmont", "City Council", "December 1, 2026", "G4k0dhS02mc", tuple(claims))
    article = Article(
        "Longmont adopts 2027 budget, advances waste rates and postpones housing discussion",
        sections,
        "Council also advances floodplain rules and airport leases and adopts a new city flag.",
    )
    report = check_article(recap, article, caption_windows(recap, segments), pages)
    (out / "check.txt").write_text(report.render(), encoding="utf-8")
    save_recap(recap, out / "recap.json")
    save_article(recap, article, out / "article", pages)
    (out / "source-manifest.json").write_text(
        json.dumps(
            {
                "scope": "Local editorial draft only; not staged or published",
                "source_directory": str(source),
                "source_sha256": {
                    name: hashlib.sha256((source / name).read_bytes()).hexdigest()
                    for name in ("transcript.json", "documents.json", "agenda.txt")
                },
                "recording": "https://www.youtube.com/watch?v=G4k0dhS02mc",
                "transcript_kind": "Existing time-aligned local Whisper small transcription",
                "evidence_ranges": source_rows,
                "article_check_passed": report.passed,
                "limits": "Deterministic name/number/citation checks are not an independent semantic judge. "
                "Editorial facts were manually traced to motion/result ranges and official agenda. "
                "No new audio listening or model judge was performed.",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(report.render())
    if not report.passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
