"""The code shown for a step is the one its own words give."""
import json
from pathlib import Path

import pytest

GUIDE = json.loads((Path(__file__).parents[1] / "dist" / "guide.json").read_text(encoding="utf-8"))
STEPS = {step["id"]: step for section in GUIDE["sections"] for step in section["steps"]}


def test_every_code_is_in_the_step_itself():
    coded = [step for step in STEPS.values() if step.get("fairyRing")]
    assert len(coded) == 80
    assert all(step["fairyRing"] in step["text"] for step in coded)


@pytest.mark.parametrize("step, code", [
    ("ff44455429", "CKS"),  # Ardy Cloak -> CKS
    ("753eedac7d", "DKS"),  # Ardougne Cape Teleport->DKS
    ("7c48d40e2c", "AJP"),  # AJP Fairy Ring
    ("3a5f38735d", None),   # "confident going to DKS in Rune Armour": the kings, not the ring
    ("329221d01b", None),   # a list of tasks and the rings near them
    ("5d84b98fe5", None),   # Fairy Ring -> Zanaris has no code
])
def test_the_code_of_a_step(step, code):
    assert STEPS[step].get("fairyRing") == code
