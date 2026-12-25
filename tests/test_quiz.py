"""The Natural History Quiz: every display led to once, every question with one answer."""
import json
import re
from pathlib import Path

GUIDE = json.loads((Path(__file__).parent.parent / "dist" / "guide.json").read_text(encoding="utf-8"))
STEP = next(s for section in GUIDE["sections"] for s in section["steps"] if s["id"] == "b721b17da2")


def words(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def test_six_questions_for_each_of_the_fourteen_displays():
    assert len(STEP["quiz"]) == 14 * 6
    for one in STEP["quiz"]:
        assert len({words(o) for o in one["options"]}) == 3 and one["answer"] in one["options"], one


def test_neither_the_question_nor_the_options_can_be_mistaken():
    assert len({words(one["question"]) for one in STEP["quiz"]}) == 84
    assert len({tuple(sorted(map(words, one["options"]))) for one in STEP["quiz"]}) == 84


def test_every_display_is_led_to_once_until_it_is_finished():
    first, *displays, last = STEP["journey"]["whenIn"]
    assert first["dialogue"] == ["Sure thing."] and first["ids"] == last["ids"] == [6001]
    tests = [part["when"]["all"][1]["var"] for part in displays]
    assert sorted(t["id"] for t in tests) == list(range(3672, 3686))
    assert {(t["op"], t["value"]) for t in tests} == {("<", 3)}
    assert sorted(i for part in displays for i in part["ids"]) == list(range(24605, 24619))
