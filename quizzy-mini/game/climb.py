"""Cooperative mountain-quiz rules and timing."""

from dataclasses import dataclass
import math
import time

import config
from game.game_controller import GameState, Round
from game.player import Player
from game.question_bank import QuestionBank

STEPS = ("easy", "easy", "medium", "medium", "hard")
FIRST_CHANCE_SECONDS = 30
HINT_CHANCE_SECONDS = 15
COUNTDOWN_SECONDS = 5


@dataclass(frozen=True)
class ClimbResult:
    completed: bool
    seconds: float
    rank: int | None = None


@dataclass(frozen=True)
class WorkedSolution:
    answer: str
    steps: tuple[str, ...]


@dataclass(frozen=True)
class AnswerReview:
    transcript: str
    interpretation: str
    value: float | None


class ClimbGame:
    def __init__(self, *, clock=time.monotonic, emit=None, is_speaking=None, ranking=None):
        self.clock = clock
        self.emit = emit or (lambda event, **data: None)
        self.is_speaking = is_speaking or (lambda: False)
        self.ranking = ranking
        self.question_bank = QuestionBank()
        self.answer_window = 0
        self.rankings_revision = 0
        self.reset()

    def reset(self):
        self.state = GameState.INTRODUCE
        self.team_name = ""
        self.heard_team_name = None
        self.answer_review = None
        self.player_count = config.MIN_PLAYERS
        self.players = {}
        self.round = None
        self.progress = 0
        self.retry = False
        self.result = None
        self.game_deadline = self.phase_deadline = self.paused_at = None
        self._pending_buzz = None
        self._held_since = None
        self.worked_solution = None
        self._phase_number = 0
        self._last_beep = None
        self._last_beep_at = -math.inf
        self.question_bank.reset()
        self.emit("reset")

    def configure_team(self, name: str, count: int):
        if self.state is not GameState.INTRODUCE:
            raise ValueError("Set the team name before starting the climb.")
        name = " ".join(name.split())
        if not name or len(name) > 40:
            raise ValueError("Enter a team name with 1 to 40 characters.")
        if not config.MIN_PLAYERS <= count <= config.MAX_PLAYERS:
            raise ValueError("Choose 4 or 5 players.")
        self.heard_team_name = None
        self.team_name = name
        self.player_count = count

    @property
    def team_address(self):
        return self.team_name if self.team_name.casefold().startswith("team ") else f"Team {self.team_name}"

    def start(self):
        if self.state is not GameState.INTRODUCE or not self.team_name:
            raise ValueError("Set a team name before starting a new climb.")
        self.players = {seat: Player(f"P{seat:02}", f"Player {seat}", seat, self.team_name)
                        for seat in range(1, self.player_count + 1)}
        self.transition(GameState.OPENING)
        self.say(
            f"{self.team_address}, let's begin our climb! Thanks for helping me out today. "
            "I'll ask a question, and you'll have 30 seconds to raise your hand. "
            "Once I call on you, you'll have 10 seconds to answer. "
            "If time runs out, I'll give you a hint and 15 more seconds to try. Let's go!"
        )
        self._begin_questions_when_quiet()

    def _begin_questions_when_quiet(self):
        if not self.is_speaking():
            self.game_deadline = self.clock() + config.GAME_DURATION
            self.next_question()

    def say(self, text):
        self.emit("say", text=text)
        self._sync_timers()

    @property
    def explaining_solution(self):
        return self.worked_solution is not None

    def _sync_timers(self):
        if self.game_deadline is None:
            return
        now = self.clock()
        # The full worked-solution explanation is a teaching moment -- the 5-minute clock
        # holds while Quizzy is speaking it, so an explanation is never rushed. Every other
        # line (reading a question, giving a hint, calling on a seat, feedback, etc.) does
        # NOT hold the clock -- the 5 minutes elapses regardless of whether Quizzy is
        # mid-sentence, and the end-of-game buzzer cuts it off immediately.
        teaching = self.is_speaking() and self.explaining_solution
        if self.paused_at is not None or teaching:
            if self._held_since is None:
                self._held_since = now
        elif self._held_since is not None:
            delay = now - self._held_since
            self.game_deadline += delay
            if self.phase_deadline is not None:
                self.phase_deadline += delay
            self._held_since = None

    def timer_now(self):
        return self._held_since if self._held_since is not None else self.clock()

    def transition(self, state):
        self.state = state
        self.emit("state", state=state.name)

    def next_question(self, *, transition_line: str | None = None):
        self.worked_solution = None
        self.answer_review = None
        self.phase_deadline = None
        self._pending_buzz = None
        self.retry = False
        difficulty = STEPS[self.progress]
        question = self.question_bank.next_at_level(difficulty)
        if self.round is not None:
            self.say(transition_line or "Next question.")
        self.round = Round(question)
        self.transition(GameState.ASK)
        self.emit("question", question=question["question"], difficulty=difficulty)
        self.say(question["question"])
        if not self.is_speaking():
            self.open_chance(FIRST_CHANCE_SECONDS)

    def open_chance(self, seconds):
        self._phase_number += 1
        self.phase_deadline = self.timer_now() + seconds
        self.transition(GameState.BUZZ_OPEN)
        if self._pending_buzz is not None:
            seat = self._pending_buzz
            self._pending_buzz = None
            self._call(seat)
        else:
            self.emit("buzz_open", seats=self.eligible_seats())

    def eligible_seats(self):
        return tuple(self.players) if self.state is GameState.BUZZ_OPEN else ()

    def request_manual_buzz(self, seat):
        self.update()
        if seat not in self.players:
            raise ValueError(f"Seat {seat} is not registered.")
        if self.paused_at is not None:
            raise ValueError("Resume the climb before buzzing.")
        if self.state in (GameState.ASK, GameState.HINT_THINK):
            if self._pending_buzz is not None:
                raise ValueError(f"A buzz for seat {self._pending_buzz} is already queued.")
            self._pending_buzz = seat
            return False
        if not self.buzz(seat):
            raise ValueError("Wait for this question's buzz window.")
        return True

    def buzz(self, seat):
        if self.state is not GameState.BUZZ_OPEN or self.paused_at is not None:
            return False
        phase = self._phase_number
        self.update()
        if (self._phase_number != phase or self.state is not GameState.BUZZ_OPEN
                or seat not in self.players or self._held_since is not None):
            return False
        self._call(seat)
        return True

    def _call(self, seat):
        self.round.player = self.players[seat]
        if not self.retry:
            self.phase_deadline = None  # The first answer clock starts after the callout.
        self.transition(GameState.CALL)
        self.emit("look_at_seat", seat=seat)
        self.say(f"{self.team_address}, what is your answer?")
        if not self.is_speaking():
            self.open_answer()

    def open_answer(self):
        if self.phase_deadline is None:
            self._phase_number += 1
            self.phase_deadline = self.timer_now() + config.ANSWER_DURATION
        self.transition(GameState.JUDGE)
        deadline = min(self.phase_deadline, self.game_deadline)
        self.answer_window += 1
        self.emit("answer_open", seat=self.round.player.seat_id, timeout=max(0, deadline - self.timer_now()),
                  window_id=self.answer_window)

    def review_answer(self, *, seat, window_id, transcript, interpretation, value):
        self.update()
        if (self.state is not GameState.JUDGE or self.paused_at is not None
                or seat != self.round.player.seat_id or window_id != self.answer_window):
            return False
        self.answer_review = AnswerReview(transcript, interpretation, value)
        self.transition(GameState.REVIEW)
        return True

    def reject_answer(self):
        self.update()
        if self.answer_review is None or self.paused_at is not None:
            return False
        self.answer_review = None
        self.transition(GameState.CALL)
        self.say("Please say your answer again.")
        if not self.is_speaking():
            self.open_answer()
        return True

    def answer(self, value=None, *, judgment=None):
        self.update()
        if self.paused_at is not None or self.state not in (GameState.JUDGE, GameState.REVIEW):
            return False
        if value is None and self.answer_review is not None:
            value = self.answer_review.value
        self.answer_review = None
        correct = judgment
        if correct is None:
            correct = (isinstance(value, (int, float)) and not isinstance(value, bool)
                       and math.isclose(value, self.round.question["answer"], rel_tol=0, abs_tol=1e-6))
        feedback = {"correct": correct}
        if not correct and value is not None:
            feedback["value"] = value
        self.emit("answer_feedback", **feedback)
        if correct:
            self.progress += 1
            self.emit("climb_progress", progress=self.progress)
            if self.progress == len(STEPS):
                self.finish(True)
            else:
                if STEPS[self.progress] != STEPS[self.progress - 1]:
                    self.say(f"{self.team_address}, you reached the {STEPS[self.progress]} level!")
                self.next_question(transition_line="Good job -- let's go to our next climb!")
        else:
            self.missed_chance()
        return True

    def missed_chance(self, *, timed_out: bool = False):
        self.phase_deadline = None
        self.answer_review = None
        if self.retry:
            self.transition(GameState.SOLUTION)
            self._advance_solution()
            return
        self.retry = True
        self.transition(GameState.HINT_THINK)
        self.emit("look_neutral")
        if timed_out:
            self.emit("hint_timeout_buzzer")  # a sound effect, not spoken words
            self.say("Time's over - I'll give you guys a hint!")
        self.say(f"Hint: {self.round.question['hint']} You've got 15 more seconds.")
        if not self.is_speaking():
            self.open_chance(HINT_CHANCE_SECONDS)

    def _advance_solution(self):
        if self.is_speaking():
            return
        if not self.explaining_solution:
            self.explain_solution()
        if not self.is_speaking():
            self.next_question(transition_line="Don't worry, you've got this -- let's try another one!")

    def explain_solution(self):
        question = self.round.question
        self.emit("look_neutral")
        answer = f"{question['answer']:g} {question['unit']}".strip()
        steps = tuple(question["solution"])
        self.worked_solution = WorkedSolution(answer, steps)
        narration = " ".join(step.rstrip(". ") + "." for step in steps)
        self.say(f"The answer is {answer}. Here's how to solve it. {narration}")

    def update(self):
        if self.state is GameState.OPENING:
            self._begin_questions_when_quiet()
            return
        if self.state in (GameState.INTRODUCE, GameState.END):
            return
        self._sync_timers()
        if self._held_since is not None:
            return
        now = self.clock()
        if now >= self.game_deadline:
            self.finish(False)
            return
        if self.phase_deadline is not None and now >= self.phase_deadline:
            self.missed_chance(timed_out=True)
        elif not self.is_speaking():
            if self.state is GameState.ASK:
                self.open_chance(FIRST_CHANCE_SECONDS)
            elif self.state is GameState.HINT_THINK:
                self.open_chance(HINT_CHANCE_SECONDS)
            elif self.state is GameState.CALL:
                self.open_answer()
            elif self.state is GameState.SOLUTION:
                self._advance_solution()
        if self._held_since is None:
            self._countdown_beep()

    def _countdown_beep(self):
        if self.is_speaking():
            return
        now = self.clock()
        deadline, timer = self.game_deadline, "game"
        if self.phase_deadline is not None and self.phase_deadline < deadline:
            deadline, timer = self.phase_deadline, self._phase_number
        seconds = math.ceil(deadline - now)
        tick = (timer, seconds)
        if (1 <= seconds <= COUNTDOWN_SECONDS and tick != self._last_beep
                and now - self._last_beep_at >= 0.8):
            self._last_beep = tick
            self._last_beep_at = now
            self.emit("countdown_beep")

    def finish(self, completed):
        seconds = self.elapsed_time()
        rank = None
        if self.ranking is not None:
            rank = self.ranking.record(self.team_name, seconds, self.progress)
        self.answer_review = None
        self.result = ClimbResult(completed, seconds, rank)
        self.game_deadline = self.phase_deadline = None
        self._held_since = None
        self.transition(GameState.END)
        if completed:
            self.emit("look_neutral")
            self.say(
                f"Congratulations, {self.team_address}! You've helped me reach the summit! "
                f"Thank you so much for joining me on this journey -- you can check the "
                f"leaderboard on the screen."
            )
        else:
            self.emit("game_over_buzzer")  # a sound effect, not spoken words
            self.say(
                "Uh-oh, time's up! Five minutes are over. You all did a great job -- go check "
                "your name on the leaderboard, right on the screen. Thanks so much for helping "
                "me climb this mountain today!"
            )

    def clear_rankings(self):
        if self.ranking is None:
            return False
        self.ranking.clear()
        self.rankings_revision += 1
        return True

    def remaining_game_time(self):
        if self.game_deadline is None:
            return 0.0 if self.result else config.GAME_DURATION
        return max(0.0, self.game_deadline - self.timer_now())

    def elapsed_time(self):
        if self.result is not None:
            return self.result.seconds
        return config.GAME_DURATION - self.remaining_game_time()

    def skip(self):
        if self.game_deadline is None or self.paused_at is not None or self.explaining_solution:
            return False
        self.next_question()
        return True

    def pause(self):
        self.update()
        if self.game_deadline is None or self.paused_at is not None:
            return False
        self.paused_at = self.clock()
        self._sync_timers()
        return True

    def resume(self):
        if self.paused_at is None:
            return False
        self.paused_at = None
        self._sync_timers()
        if self.state is GameState.JUDGE:
            self.open_answer()
        return True
