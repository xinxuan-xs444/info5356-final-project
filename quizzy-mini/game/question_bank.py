"""Load, validate, and select math questions for each game."""

import json
import math
import random
from pathlib import Path

from config import EASY_OPENING_QUESTIONS, QUESTION_COUNT

DIFFICULTIES = ("easy", "medium", "hard")


class QuestionBank:
    def __init__(self, path: str | Path | None = None, *, rng=None) -> None:
        default_bank = path is None
        path = Path(__file__).with_name("questions.json") if default_bank else Path(path)
        with path.open(encoding="utf-8") as file:
            self.questions = json.load(file)
        self._validate()
        if default_bank and len(self.questions) != QUESTION_COUNT:
            raise ValueError(f"Expected {QUESTION_COUNT} questions in {path}")
        self.rng = rng if rng is not None else random.Random()
        self.reset()

    def _validate(self) -> None:
        if not isinstance(self.questions, list) or not self.questions:
            raise ValueError("The question bank must contain a nonempty list")
        seen = set()
        for question in self.questions:
            if not isinstance(question, dict):
                raise ValueError("Every question must be an object")
            question_id = question.get("id")
            if type(question_id) is not int or question_id in seen:
                raise ValueError(f"Invalid or duplicate question ID: {question_id}")
            seen.add(question_id)
            if question.get("difficulty") not in DIFFICULTIES:
                raise ValueError(f"Question {question_id}: invalid difficulty")
            for field in ("question", "unit", "hint", "mini_question"):
                value = question.get(field)
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"Question {question_id}: invalid {field}")
            for field in ("answer", "mini_answer"):
                value = question.get(field)
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError(f"Question {question_id}: invalid {field}")
            steps = question.get("solution")
            if not isinstance(steps, list) or not steps or any(
                not isinstance(step, str) or not step.strip() for step in steps
            ):
                raise ValueError(f"Question {question_id}: missing solution steps")

    def get_questions(self) -> list[dict]:
        return list(self.questions)

    def reset(self) -> None:
        groups = {}
        for difficulty in DIFFICULTIES:
            group = [q for q in self.questions if q["difficulty"] == difficulty]
            self.rng.shuffle(group)
            groups[difficulty] = group

        self._regular = iter(groups["easy"][:EASY_OPENING_QUESTIONS] + groups["medium"])
        self._sudden_death = iter(groups["hard"])
        self._climb_groups = {level: list(group) for level, group in groups.items()}
        self._climb_positions = dict.fromkeys(DIFFICULTIES, 0)

    def next_at_level(self, difficulty: str) -> dict:
        """Choose another question at this level, reshuffling only after using the pool."""
        group = self._climb_groups[difficulty]
        index = self._climb_positions[difficulty]
        if index == len(group):
            last = group[-1]["id"]
            self.rng.shuffle(group)
            if len(group) > 1 and group[0]["id"] == last:
                group[0], group[1] = group[1], group[0]
            index = 0
        self._climb_positions[difficulty] = index + 1
        return group[index]

    def next_question(self, *, sudden_death: bool = False) -> dict | None:
        return next(self._sudden_death if sudden_death else self._regular, None)
