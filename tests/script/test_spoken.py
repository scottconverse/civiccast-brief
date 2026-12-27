"""An audio script says only what the meeting's own record says, line by line."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from civiccast_brief.article import ground
from civiccast_brief.article.writer import article_from_dict
from civiccast_brief.script import cli
from civiccast_brief.script.llm import ModelUnreachable
from civiccast_brief.script.recap import Claim, Recap, load_recap, save_recap
from civiccast_brief.script.spoken import CHECK_NAME, Records, SpokenCheck
from civiccast_brief.script.story import story_recap
from civiccast_brief.script.writer import CHAPTER, ScriptLine, load_script, script_to_dict

CAPTIONS = [
    (0, "good evening and welcome to the meeting of the city council"),
    (600, "the motion to rezone the frontier avenue property carries six to one"),
    (1200, "we thank the parks crew for planting forty trees on main street"),
]
INTRO = ScriptLine(
    "S1",
    "Welcome to CivicCast Brief. This is the Boulder City Council meeting of November twelfth, "
    "twenty twenty-six.",
)
REZONING = ScriptLine(CHAPTER, "Frontier Avenue rezoning", ("c01",))
REZONED = ScriptLine("S2", "The council approved the Frontier Avenue rezoning.", ("c01",))
REFUSED = ScriptLine("S2", "The council voted down the Frontier Avenue rezoning.", ("c01",))
SIX = ScriptLine("S1", "It passed six to one.", ("c01",))
PARKS = ScriptLine(CHAPTER, "Main Street trees", ("c02",))
TREES = ScriptLine("S2", "The parks crew planted forty trees on Main Street.", ("c02",))
RIGHT = ScriptLine("S1", "Right.")
NOTE = ScriptLine("S1", "Should we keep the final line short and clear?")
OUTRO = ScriptLine("S2", "Watch the full meeting on the city's YouTube channel.")

VOTE_SAID = "rezone the frontier avenue property carries six to one"
TREES_SAID = "the parks crew for planting forty trees"
#: What the reader finds in each line: (verdict, proof, problem).
FACTS = {
    INTRO.text: ("no fact", "", ""),
    OUTRO.text: ("no fact", "", ""),
    RIGHT.text: ("no fact", "", ""),
    NOTE.text: ("missing", "", "talk about writing the script, not about the meeting"),
    REZONING.text: ("supported", VOTE_SAID, ""),
    REZONED.text: ("supported", VOTE_SAID, ""),
    REFUSED.text: ("wrong", VOTE_SAID, '"voted down": the motion carried'),
    PARKS.text: ("supported", TREES_SAID, ""),
    TREES.text: ("supported", TREES_SAID, ""),
}
GOOD = [INTRO, REZONING, REZONED, SIX, PARKS, TREES, RIGHT, OUTRO]


class Reader:
    """Knows ``FACTS``; "It passed six to one." is true only just after the rezoning."""

    def __init__(self, facts=FACTS):
        self.facts, self.prompts = facts, []

    @property
    def read(self) -> list[str]:
        """Every line asked about, in order."""
        return [line["line"] for row in self.rows() for line in row["lines"]]

    def rows(self) -> list[dict]:
        return [row for p in self.prompts for row in json.loads(p.split("\nROWS\n", 1)[1])]

    def _found(self, row, text):
        if text == SIX.text:
            true = "rezoning" in row["context"]
            return ("supported" if true else "wrong", VOTE_SAID, "that was the rezoning")
        return self.facts.get(text, ("missing", "", "not in the record"))

    def __call__(self, prompt: str):
        self.prompts.append(prompt)
        out = []
        for row in json.loads(prompt.split("\nROWS\n", 1)[1]):
            for line in row["lines"]:
                verdict, proof, problem = self._found(row, line["line"])
                found = {"verdict": verdict, "proof": proof, "problem": problem}
                out.append({"index": line["index"], **found})
        return json.dumps({"rows": out}), None


def _meeting(folder: Path, body: str = "City Council", day: str = "November 12, 2026") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    claims = (
        Claim("c01", "Frontier Avenue rezoning", "The council approved the Frontier Avenue "
              "rezoning; the vote was 6 to 1.", "0:10:00", CAPTIONS[1][1]),
        Claim("c02", "Main Street trees", "The parks crew planted 40 trees on Main Street.",
              "0:20:00", CAPTIONS[2][1]),
    )  # fmt: skip
    save_recap(Recap("Boulder", body, day, "v", claims), folder / "recap.json")
    segments = [
        {"start": at, "end": at + 5, "text": text, "turn_start": False} for at, text in CAPTIONS
    ]
    (folder / "transcript.json").write_text(
        json.dumps({"video_id": "v", "title": body, "segments": segments}), "utf-8"
    )
    return folder / "recap.json"


class Studio:
    """One meeting folder, with the script writer and the second reader both faked."""

    def __init__(self, folder: Path, patch: pytest.MonkeyPatch):
        self.folder, self.patch, self.asked = folder, patch, []
        self.recap = _meeting(folder)
        self.script = folder / "script.json"

    def read_by(self, reader) -> None:
        self.patch.setattr(ground, "second_reader", lambda _body="": reader)

    def write(self, reader, lines, *extra: str) -> int:
        def writer(_args, _recap):
            def complete(prompt: str) -> str:
                self.asked.append(prompt)
                return "\n".join(json.dumps(row) for row in script_to_dict(lines))

            return complete

        self.patch.setattr(cli, "_writer", writer)
        self.read_by(reader)
        out = self.script.with_suffix(".txt")
        return cli.main(["write", "--recap", str(self.recap), "--out", str(out), *extra])

    def check(self) -> tuple[int, str]:
        report = self.folder / "report.txt"
        argv = ["check", "--recap", str(self.recap), "--script", str(self.script)]
        code = cli.main([*argv, "--report", str(report)])
        return code, report.read_text("utf-8")

    def repair(self) -> tuple[int, list[ScriptLine]]:
        out = self.folder / "script-final.txt"
        argv = ["repair", "--recap", str(self.recap), "--script", str(self.script)]
        code = cli.main([*argv, "--out", str(out)])
        return code, load_script(out.with_suffix(".json"))


@pytest.fixture
def studio(tmp_path, monkeypatch) -> Studio:
    return Studio(tmp_path / "meeting", monkeypatch)


def _down(_prompt):
    raise ModelUnreachable("model server unreachable")


def test_a_true_script_passes_and_every_line_and_title_was_read(studio) -> None:
    reader = Reader()
    assert studio.write(reader, GOOD) == 0
    assert sorted(reader.read) == sorted(line.text for line in GOOD)


def test_a_reversed_outcome_goes_back_with_its_words_and_the_records(studio) -> None:
    lines = [INTRO, REZONING, REFUSED, PARKS, TREES, OUTRO]
    reader = Reader()
    assert studio.write(reader, lines) == 1
    asked = len(reader.prompts)
    code, report = studio.check()
    assert code == 1
    assert REFUSED.text in report
    assert VOTE_SAID in report
    assert len(reader.prompts) == asked, "a saved finding is not asked for again"


def test_what_still_fails_is_cut_and_the_rest_is_read_in_its_new_place(studio) -> None:
    # "It passed six to one." would follow the trees once the line it leans on is gone.
    plan = ScriptLine("S1", "The council also took up the rezoning.", ("c01",))
    studio.write(Reader(), [INTRO, REZONING, REZONED, PARKS, TREES, plan, SIX, OUTRO])
    code, kept = studio.repair()
    assert (code, kept) == (0, [INTRO, REZONING, REZONED, PARKS, TREES, OUTRO])


def test_a_chapter_that_loses_its_only_fact_goes_with_it(studio) -> None:
    studio.write(Reader(), [INTRO, REZONING, REFUSED, PARKS, TREES, OUTRO])
    assert studio.repair() == (0, [INTRO, PARKS, TREES, OUTRO])


def test_a_note_to_the_writer_spoken_as_a_question_is_cut(studio) -> None:
    lines = [INTRO, REZONING, REZONED, NOTE, OUTRO]
    assert studio.write(Reader(), lines) == 1
    assert studio.repair() == (0, [INTRO, REZONING, REZONED, OUTRO])


PLAIN_INTRO = ScriptLine(
    "S1",
    "Welcome to CivicCast Brief. I'm Pat. Today we're covering the City Council of Boulder "
    "meeting of November twelfth, twenty twenty-six.",
)
PLAIN_OUTRO = ScriptLine(
    "S2", "Alex here. You can find the meeting recording on the city's YouTube channel."
)


def test_an_intro_and_a_sign_off_that_stay_unproven_give_way_to_plain_ones(studio) -> None:
    intro = ScriptLine("S1", f"{INTRO.text} The council voted down the rezoning.")
    outro = ScriptLine("S2", f"The mayor stole the money. {OUTRO.text}")
    # The reader knows neither plain line: code vouches for what it built from the header.
    assert studio.write(Reader(), [intro, *GOOD[1:-1], outro]) == 1
    assert studio.repair() == (0, [PLAIN_INTRO, *GOOD[1:-1], PLAIN_OUTRO])


def test_a_plain_intro_the_reader_once_refused_still_stands_when_code_builds_it(studio) -> None:
    assert studio.write(Reader(), [PLAIN_INTRO, *GOOD[1:]]) == 1
    assert studio.repair() == (0, [PLAIN_INTRO, *GOOD[1:]])


def test_an_intro_with_a_number_no_claim_has_gives_way_too(studio) -> None:
    intro = ScriptLine("S1", f"{INTRO.text} Ninety people came.")
    assert studio.write(Reader(), [intro, *GOOD[1:]]) == 1
    assert studio.repair() == (0, [PLAIN_INTRO, *GOOD[1:]])


def test_the_plain_lines_of_a_roundup_name_the_city_and_its_first_and_last_day() -> None:
    from civiccast_brief.script.spoken import plain_frame

    days = "December 21, 2026 and November 3, 2026 and November 12, 2026"
    intro, outro = plain_frame(Recap("Boulder", "City Council and Board", days, "roundup", ()))
    assert intro.text.endswith(
        "covering public meetings for Boulder, from November third, twenty twenty-six through "
        "December twenty-first, twenty twenty-six."
    )
    assert "recordings" in outro.text


def test_a_line_that_cites_a_claim_cannot_be_waved_through_as_no_fact(studio) -> None:
    facts = {**FACTS, REFUSED.text: ("no fact", "", "")}
    assert studio.write(Reader(facts), [INTRO, REZONING, REFUSED, PARKS, TREES, OUTRO]) == 1


def test_a_false_title_gives_way_to_a_claims_topic(studio) -> None:
    title = ScriptLine(CHAPTER, "Rezoning denied", ("c01",))
    studio.write(Reader(), [INTRO, title, REZONED, OUTRO])
    code, kept = studio.repair()
    assert (code, kept[1].text) == (0, "Frontier Avenue rezoning")


def test_the_cheap_check_comes_first(studio) -> None:
    reader = Reader()
    digits = ScriptLine("S2", "The vote was 6 to 1.", ("c01",))
    assert studio.write(reader, [INTRO, REZONING, digits, OUTRO]) == 1
    assert reader.prompts == []


def test_an_outage_is_told_as_unchecked_and_cuts_nothing(studio) -> None:
    assert studio.write(_down, GOOD) == cli.UNCHECKED_EXIT
    code, report = studio.check()
    assert code == cli.UNCHECKED_EXIT
    assert "could not be checked" in report
    assert "unreachable" in report
    assert studio.repair() == (cli.UNCHECKED_EXIT, GOOD)
    studio.read_by(Reader())
    assert studio.check()[0] == 0


def _weekly(tmp_path, steps_script):
    from civiccast_brief.weekly import run as weekly

    steps = weekly.Steps(script=steps_script)
    settings = weekly.Settings(city=tmp_path, work=tmp_path, db=tmp_path / "desk.db")
    folder = tmp_path / "meeting"
    folder.mkdir(exist_ok=True)
    return weekly, lambda: weekly._script(steps, settings, folder)


def test_the_weekly_run_does_not_ask_for_a_new_script_when_the_check_is_down(tmp_path) -> None:
    calls = []

    def script(argv):
        calls.append(argv[0])
        return cli.UNCHECKED_EXIT

    weekly, run = _weekly(tmp_path, script)
    with pytest.raises(weekly.StepFailed, match="could not be checked"):
        run()
    assert calls == ["write"]


# ---------------------------------------------------------------- "no fact" is not the model's alone


class Waving(Reader):
    """Says "no fact" of the lines it was given, whatever they say."""

    def __init__(self, *lines: str):
        super().__init__()
        self.waved = lines

    def _found(self, row, text):
        return ("no fact", "", "") if text in self.waved else super()._found(row, text)


@pytest.mark.parametrize(
    "text",
    [
        "They lied to everyone about it.",
        "He stole the money.",
        "It was denied.",
        "They voted it down.",
        "Nobody opposed it.",
        "Why did they hide the report?",
        "She was fired for that.",
        "Every one of them walked out.",
    ],
)
def test_an_uncited_line_that_says_something_is_never_waved_through(studio, text) -> None:
    line = ScriptLine("S1", text)
    assert studio.write(Waving(text), [*GOOD[:3], line, *GOOD[3:]]) == 1
    assert studio.repair() == (0, GOOD)


@pytest.mark.parametrize("text", ["Okay, what came next?", "That's a big number.", "Go ahead."])
def test_a_short_reaction_or_link_may_state_nothing(studio, text) -> None:
    line = ScriptLine("S1", text)
    assert studio.write(Waving(text), [*GOOD[:4], line, *GOOD[4:]]) == 0


def test_a_short_answer_to_a_question_about_the_meeting_must_be_proven(studio) -> None:
    question = ScriptLine("S1", "Did it pass six to one?", ("c01",))
    yes = ScriptLine("S2", "Yes.")
    facts = {**FACTS, question.text: ("supported", VOTE_SAID, "")}
    reader = Waving(yes.text)
    reader.facts = facts
    assert studio.write(reader, [INTRO, REZONING, REZONED, question, yes, *GOOD[4:]]) == 1
    assert "The line says: Yes." in studio.check()[1]


@pytest.mark.parametrize(
    ("said", "refused"),
    [
        (["No."], "No."),
        (["Not yet."], "Not yet."),
        (["So, did it pass? Let's see.", "No."], "No."),
        (["Ready?", "Not yet."], None),
    ],
)
def test_a_no_is_talk_only_as_the_answer_to_talk(studio, said, refused) -> None:
    lines = [ScriptLine("S1", text) for text in said]
    code = studio.write(Waving(*said), [*GOOD[:4], *lines, *GOOD[4:]])
    if refused is None:
        assert code == 0
    else:
        assert f"The line says: {refused}" in studio.check()[1]


@pytest.mark.parametrize("extra", ["The public was not let in.", "This was no official meeting."])
def test_an_intro_or_a_sign_off_never_denies_anything_unread(studio, extra) -> None:
    intro = ScriptLine("S1", f"{INTRO.text} {extra}")
    outro = ScriptLine("S2", f"{OUTRO.text} {extra}")
    assert studio.write(Waving(intro.text), [intro, *GOOD[1:]]) == 1
    assert studio.write(Waving(outro.text), [*GOOD[:-1], outro]) == 1


def test_the_header_proves_an_intro_of_header_facts_however_the_reader_quotes_it(studio) -> None:
    quoted = "City Council meeting on November 12, 2026"
    for verdict, code in (("supported", 0), ("wrong", 1)):
        facts = {**FACTS, INTRO.text: (verdict, quoted, "")}
        (studio.folder / "script-check.json").unlink(missing_ok=True)
        assert studio.write(Reader(facts), GOOD) == code


FALSE_INTRO = f"{INTRO.text} The council voted down the rezoning."


@pytest.mark.parametrize(
    "line",
    [
        ScriptLine("S1", FALSE_INTRO),
        ScriptLine("S1", FALSE_INTRO, ("c01",)),
        ScriptLine("S1", INTRO.text.replace("November", "October")),
    ],
)
def test_an_intro_holds_the_header_facts_or_is_read_like_any_line(studio, line) -> None:
    assert studio.write(Waving(line.text), [line, *GOOD[1:]]) == 1


def test_a_sign_off_with_an_accusation_is_read_like_any_line(studio) -> None:
    line = ScriptLine("S2", f"The mayor stole the money. {OUTRO.text}")
    assert studio.write(Waving(line.text), [*GOOD[:-1], line]) == 1


@pytest.mark.parametrize("header_as_proof", [False, True])
def test_a_plain_intro_that_cites_a_claim_is_proven_by_the_header(studio, header_as_proof) -> None:
    line = ScriptLine("S1", INTRO.text, ("c01",))
    header = "Boulder City Council meeting, November 12, 2026"
    facts = {**FACTS, line.text: ("supported", header, "")} if header_as_proof else FACTS
    assert studio.write(Reader(facts), [line, *GOOD[1:]]) == 0
    saved = json.loads((studio.folder / "script-check.json").read_text("utf-8"))["lines"][0]
    assert (saved["verdict"], saved["proof"]) == ("supported", header)


def test_a_reaction_that_cites_a_claim_is_never_no_fact(studio) -> None:
    line = ScriptLine("S1", RIGHT.text, ("c02",))
    assert studio.write(Reader(), [*GOOD[:6], line, OUTRO]) == 1


# ---------------------------------------------------------------- the next run


def test_a_new_run_asks_again_about_a_line_that_was_refused(studio) -> None:
    slip = {**FACTS, INTRO.text: ("missing", "", "a slip")}
    assert studio.write(Reader(slip), GOOD) == 1
    reader = Reader()
    assert studio.write(reader, GOOD) == 0
    assert INTRO.text in reader.read
    assert REZONED.text not in reader.read, "a proven line is not read again"


def _codes(*codes: int):
    """A script command that answers with ``codes`` in turn, and what it was asked."""
    calls: list[list[str]] = []
    left = iter(codes)

    def script(argv):
        calls.append(argv)
        return next(left)

    return calls, script


@pytest.mark.parametrize(
    ("first", "then", "asked"),
    [
        ([4], [0], ["check"]),
        ([4], [1, 0], ["check", "write"]),
        ([1, 4], [1, 1, 0], ["check", "write", "repair"]),
        ([1, 1, 4], [1, 0], ["check", "repair"]),
        ([1, 1, 1, 4], [1, 0], ["check", "repair"]),
        ([4], [4], ["check"]),
    ],
)
def test_after_an_unchecked_script_the_next_run_checks_it_before_it_pays_for_another(
    tmp_path, first, then, asked
) -> None:
    calls, script = _codes(*first)
    weekly, run = _weekly(tmp_path, script)
    (tmp_path / "meeting" / "script.json").write_text("[]", "utf-8")
    with pytest.raises(weekly.StepFailed, match="could not be checked"):
        run()
    calls, script = _codes(*then)
    weekly, run = _weekly(tmp_path, script)
    if then[-1] == 0:
        run()
    else:
        with pytest.raises(weekly.StepFailed, match="could not be checked"):
            run()
    assert [argv[0] for argv in calls] == asked
    assert "--ask-again" in calls[0]


def test_a_check_that_asks_again_reads_a_refused_line_once_more(studio) -> None:
    slip = {**FACTS, INTRO.text: ("missing", "", "a slip")}
    studio.write(Reader(slip), GOOD)
    studio.read_by(Reader())
    argv = ["check", "--recap", str(studio.recap), "--script", str(studio.script)]
    assert cli.main(argv) == 1
    assert cli.main([*argv, "--ask-again"]) == 0


# ---------------------------------------------------------------- Redraft on the desk


def _redraft(folder: Path, reader, monkeypatch, *drafts) -> tuple[dict, list[str]]:
    from types import SimpleNamespace

    from civiccast_brief.review.writers import desk_writer

    monkeypatch.setattr(ground, "second_reader", lambda _body="": reader)
    _meeting(folder / "m")
    asked: list[str] = []

    def complete(prompt: str) -> str:
        asked.append(prompt)
        lines = drafts[min(len(asked), len(drafts)) - 1]
        return "\n".join(json.dumps(row) for row in script_to_dict(lines))

    item = SimpleNamespace(meeting_id="v", kind="episode", script="", article=None)
    return desk_writer(folder, complete_for=lambda _t, _b: complete)(item, "note"), asked


def test_a_redraft_on_the_desk_gets_the_same_check(tmp_path, monkeypatch) -> None:
    bad = [INTRO, REZONING, REFUSED, PARKS, TREES, OUTRO]
    made, asked = _redraft(tmp_path, Reader(), monkeypatch, bad)
    assert len(asked) == 2
    assert REFUSED.text in asked[1]
    assert REFUSED.text not in made["script"]
    assert TREES.text in made["script"]
    assert made["checks_passed"] is True


def test_a_redraft_that_lost_all_its_facts_is_refused(tmp_path, monkeypatch) -> None:
    from civiccast_brief.review.store import ReviewError

    with pytest.raises(ReviewError, match="states no fact from the meeting"):
        _redraft(tmp_path, Reader(), monkeypatch, [INTRO, REFUSED, OUTRO])


def test_a_redraft_that_could_not_be_checked_never_says_checks_passed(
    tmp_path, monkeypatch
) -> None:
    made, asked = _redraft(tmp_path, _down, monkeypatch, GOOD)
    assert len(asked) == 1
    assert made["checks_passed"] is False
    assert "could not be checked" in made["checks_note"]


# ---------------------------------------------------------------- the roundup


def test_a_roundup_line_is_read_against_its_own_meetings_record(tmp_path, monkeypatch) -> None:
    council = _meeting(tmp_path / "council", day="November 12, 2026")
    board = _meeting(tmp_path / "board", "Planning Board", "November 10, 2026")
    data = json.loads((board.parent / "transcript.json").read_text("utf-8"))
    data["segments"][1]["text"] = "the board denies the setback appeal on a voice vote"
    (board.parent / "transcript.json").write_text(json.dumps(data), "utf-8")
    folder = tmp_path / "roundup"
    folder.mkdir()
    argv = ["roundup", "--recap", str(council), "--recap", str(board)]
    assert cli.main([*argv, "--out", str(folder / "recap.json")]) == 0

    studio = Studio.__new__(Studio)
    studio.folder, studio.patch, studio.asked = folder, monkeypatch, []
    studio.recap, studio.script = folder / "recap.json", folder / "script.json"
    intro = ScriptLine(
        "S1", "Welcome to CivicCast Brief, with the meetings of November tenth and twelfth."
    )
    # The older meeting comes first: m1 is the board, m2 the council.
    title = ScriptLine(CHAPTER, "Frontier Avenue rezoning", ("m2-c01",))
    line = ScriptLine("S2", REZONED.text, ("m2-c01",))
    both = ScriptLine("S1", "Both bodies thanked the parks crew.", ("m1-c02", "m2-c02"))
    facts = {
        **FACTS,
        intro.text: ("no fact", "", ""),
        both.text: ("supported", TREES_SAID, ""),
    }
    reader = Reader(facts)
    assert studio.write(reader, [intro, title, line, both, OUTRO]) == 0
    records = {row["lines"][0]["line"]: json.dumps(row["record"]) for row in reader.rows()}
    assert "six to one" in records[line.text]
    assert "setback appeal" not in records[line.text]
    assert "setback appeal" in records[both.text]
    assert "six to one" in records[both.text]
    assert records[intro.text] == "[]"


def test_a_roundup_whose_meetings_are_not_known_could_not_be_checked(tmp_path, monkeypatch) -> None:
    studio = Studio(tmp_path / "roundup", monkeypatch)
    recap = json.loads(studio.recap.read_text("utf-8"))
    recap["video_id"] = "roundup"
    studio.recap.write_text(json.dumps(recap), "utf-8")
    assert studio.write(Reader(), GOOD) == cli.UNCHECKED_EXIT


# ----- A script made from the finished story -------------------------------------------------


def _from_story(folder: Path, text: str) -> SpokenCheck:
    recap_file = _meeting(folder)
    story = {"headline": "Council weighs rezoning", "sections": [
        {"heading": "Frontier Avenue", "paragraphs": [{"text": text, "cites": ["c01"]}]}
    ]}  # fmt: skip
    recap = story_recap(load_recap(recap_file), article_from_dict(story))
    return SpokenCheck(recap, Records(recap_file, recap, None, None), folder / CHECK_NAME)


POSTPONED = "The council postponed the Frontier Avenue rezoning to January."


def test_a_story_s_script_is_read_against_the_story_and_not_the_meeting_record(
    tmp_path, monkeypatch
):
    """The captions say that the motion carried, and the story does not: the script may not."""
    check = _from_story(tmp_path, POSTPONED)
    later = ScriptLine("S1", "The council put off the rezoning until January.", ("p01-1",))
    record = ScriptLine("S1", "The minutes were not available.", ("p01-1",))
    lines = [INTRO, replace(REZONING, claim_ids=("p01-1",)), later, REZONED, record, OUTRO]
    told = "postponed the Frontier Avenue rezoning to January"
    reader = Reader(FACTS | {
        REZONING.text: ("supported", told, ""),
        later.text: ("supported", told, ""),
        REZONED.text: ("supported", VOTE_SAID, ""),  # words of the captions only
    })  # fmt: skip
    monkeypatch.setattr(ground, "second_reader", lambda _body="": reader)
    check.read(lines)
    assert check.unbacked(lines) == {3, 4}
    assert all(POSTPONED in str(row) for row in reader.rows())
    assert not any("carries six to one" in prompt for prompt in reader.prompts)
    assert all("It is the only source" in prompt for prompt in reader.prompts)
    assert "against the story" in check.issues(lines)[0].message


def test_a_finding_from_an_older_text_of_the_story_is_not_used(tmp_path, monkeypatch):
    proof = "approved the Frontier Avenue rezoning on Tuesday"
    reader = Reader(FACTS | {REZONED.text: ("supported", proof, "")})
    monkeypatch.setattr(ground, "second_reader", lambda _body="": reader)
    lines = [INTRO, REZONED, OUTRO]
    first = _from_story(tmp_path, "The council approved the Frontier Avenue rezoning on Tuesday.")
    first.read(lines)
    assert first.unbacked(lines) == set()
    edited = _from_story(tmp_path, POSTPONED)
    edited.read(lines)
    assert edited.unbacked(lines) == {1}
