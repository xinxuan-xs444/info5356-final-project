"""Game-clock and input regressions for the cooperative climb."""

from functools import partial
import sqlite3
from threading import Event

import pytest

from game.climb import ClimbGame, HINT_CHANCE_SECONDS, STEPS
from game.climb_ranking import ClimbRanking, RankedClimb
from game.game_controller import GameState
from main import create_game
from operator_ui.climb_console import ClimbConsole
from speech.speech import HeardAnswer


class Clock:
    now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def start(game, count=4, name="Peak Seekers"):
    game.configure_team(name, count)
    game.start()


def answer(game, correct, seat=1):
    assert game.buzz(seat)
    assert game.answer(judgment=correct)


def test_five_cooperative_steps_and_persistent_rank(tmp_path):
    path = tmp_path / "ranks.sqlite3"
    ranking = ClimbRanking(path)
    ranking.record("Earlier group", 140.0, 5)
    ranking.record("Fast group", 25.0, 5)
    clock = Clock()
    events = []
    game = ClimbGame(clock=clock, emit=lambda event, **data: events.append((event, data)), ranking=ranking)
    start(game, 5)
    assert game.elapsed_time() == 0
    assert game.eligible_seats() == (1, 2, 3, 4, 5)
    for index, level in enumerate(STEPS, 1):
        assert game.round.question["difficulty"] == level
        clock.advance(8.25)
        assert game.buzz(5)
        assert game.answer(game.round.question["answer"])
        assert game.progress == index
    assert game.state is GameState.END
    assert game.result.completed
    assert game.result.seconds == 41.25
    assert game.result.rank == 2
    assert ("say", {"text": "Team Peak Seekers, what is your answer?"}) in events
    clock.advance(400)
    game.update()
    assert game.elapsed_time() == 41.25
    ranking.close()
    ranking = ClimbRanking(path)
    assert ranking.top() == [
        RankedClimb(1, "Fast group", 25, 5),
        RankedClimb(2, "Peak Seekers", 41, 5),
        RankedClimb(3, "Earlier group", 140, 5),
    ]
    ranking.close()



def test_ranking_compares_visible_seconds_then_correct_answers_and_shares_ties():
    ranking = ClimbRanking(":memory:")
    try:
        ranking.record("One correct", 300, 1)
        ranking.record("Earlier fraction", 207.1, 5)
        assert ranking.record("Same second", 207.9, 5) == 1
        assert ranking.record("Three correct", 300, 3) == 3
        assert ranking.record("Also three correct", 300, 3) == 3
        assert ranking.top() == [
            RankedClimb(1, "Earlier fraction", 207, 5),
            RankedClimb(1, "Same second", 207, 5),
            RankedClimb(3, "Three correct", 300, 3),
            RankedClimb(3, "Also three correct", 300, 3),
            RankedClimb(5, "One correct", 300, 1),
        ]
    finally:
        ranking.close()


def test_existing_completed_climbs_migrate_with_five_correct(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("CREATE TABLE climbs (id INTEGER PRIMARY KEY, team TEXT NOT NULL, "
                           "milliseconds INTEGER NOT NULL)")
        connection.execute("INSERT INTO climbs (team, milliseconds) VALUES ('Daisy', 207641)")
    connection.close()
    ranking = ClimbRanking(path)
    try:
        assert ranking.top() == [RankedClimb(1, "Daisy", 207, 5)]
        assert ranking.record("New team", 207.9, 5) == 1
        assert len(ranking.top()) == 2
    finally:
        ranking.close()


def test_spoken_question_hint_and_call_control_window_boundaries():
    clock = Clock()
    events = []
    pending = False

    def emit(event, **data):
        nonlocal pending
        if event == "say":
            pending = True
        events.append((event, data))

    game = ClimbGame(clock=clock, emit=emit, is_speaking=lambda: pending)
    start(game)
    assert game.state is GameState.OPENING
    clock.advance(32)
    game.update()
    assert game.state is GameState.OPENING
    assert game.elapsed_time() == 0
    assert game.game_deadline is None and game.phase_deadline is None
    assert game.round is None
    assert not game.skip()
    assert not any(event in ("question", "countdown_beep", "buzz_open") for event, _ in events)
    pending = False
    game.update()
    assert game.game_deadline == clock() + 300
    assert game.elapsed_time() == 0
    assert game.state is GameState.ASK
    clock.advance(10)
    game.update()
    assert game.state is GameState.ASK
    assert game.phase_deadline is None
    assert game.elapsed_time() == 10
    assert not game.buzz(1)
    pending = False
    game.update()
    assert game.phase_deadline == clock() + 30
    clock.advance(29.9)
    game.update()
    assert game.state is GameState.BUZZ_OPEN
    clock.advance(0.1)
    assert not game.buzz(2)
    assert game.state is GameState.HINT_THINK
    assert game.phase_deadline is None
    clock.advance(4)
    game.update()
    assert game.state is GameState.HINT_THINK
    # Giving a hint does NOT hold the 5-minute clock (only the worked-solution explanation
    # does), so these 4 seconds of hint narration count against elapsed time as they happen.
    assert game.elapsed_time() == 44
    pending = False
    game.update()
    assert game.phase_deadline == clock() + HINT_CHANCE_SECONDS
    assert game.buzz(2)
    assert game.state is GameState.CALL
    clock.advance(3)
    pending = False
    game.update()
    assert game.state is GameState.JUDGE
    assert events[-1] == ("answer_open", {"seat": 2, "timeout": 12, "window_id": 1})



def test_late_buzz_gets_full_answer_window_after_callout():
    clock = Clock()
    events = []
    speaking = False

    def emit(event, **data):
        nonlocal speaking
        events.append((event, data))
        if event == "say" and data["text"].endswith("what is your answer?"):
            speaking = True

    game = ClimbGame(clock=clock, emit=emit, is_speaking=lambda: speaking)
    start(game)
    clock.advance(29.5)
    assert game.buzz(1)
    assert game.state is GameState.CALL
    assert game.phase_deadline is None
    clock.advance(4)
    game.update()
    assert game.state is GameState.CALL
    assert game.elapsed_time() == 33.5
    speaking = False
    game.update()
    assert game.phase_deadline == clock() + 10
    assert events[-1] == ("answer_open", {"seat": 1, "timeout": 10, "window_id": 1})
    clock.advance(9.5)
    assert game.answer(game.round.question["answer"])


def test_first_answer_window_is_capped_by_the_game_deadline():
    clock = Clock()
    events = []
    game = ClimbGame(clock=clock, emit=lambda event, **data: events.append((event, data)))
    start(game)
    clock.advance(293)
    assert game.skip()
    assert game.buzz(1)
    assert events[-1] == ("answer_open", {"seat": 1, "timeout": 7, "window_id": 1})
    clock.advance(7)
    game.update()
    assert game.state is GameState.END


@pytest.mark.parametrize("last_chance", ["wrong", "timeout"])
def test_retry_uses_one_chance_then_new_question_at_same_level(last_chance):
    clock = Clock()
    game = ClimbGame(clock=clock)
    start(game)
    answer(game, True)
    question = game.round.question
    answer(game, False)
    assert game.round.question is question
    assert game.retry
    assert game.phase_deadline == clock() + 15
    if last_chance == "wrong":
        answer(game, False, seat=4)
    else:
        clock.advance(15)
        game.update()
    assert game.progress == 1
    assert game.round.question["difficulty"] == "easy"
    assert game.round.question["id"] != question["id"]
    assert not game.retry
    assert game.phase_deadline == clock() + 30
    answer(game, False)
    answer(game, True)
    assert game.progress == 2
    assert game.round.question["difficulty"] == "medium"


def test_game_timeout_takes_priority_and_ranks_progress():
    clock = Clock()
    ranking = ClimbRanking(":memory:")
    lines = []
    game = ClimbGame(clock=clock, ranking=ranking,
                     emit=lambda event, **data: lines.append(data["text"]) if event == "say" else None)
    start(game)
    for _ in range(4):
        answer(game, True)
    clock.advance(285)
    game.update()
    assert game.buzz(1)
    clock.advance(15)
    assert not game.answer(judgment=True)
    assert game.result is not None
    assert not game.result.completed
    assert game.result.seconds == 300
    assert game.progress == 4
    assert lines[-1].startswith("Uh-oh, time's up!")
    assert game.worked_solution is None  # no post-hoc explanation on a timeout ending
    assert game.result.rank == 1
    assert ranking.top() == [RankedClimb(1, "Peak Seekers", 300, 4)]
    game.reset()
    start(game, name="At Base Camp")
    clock.advance(300)
    game.update()
    assert game.result.rank == 2
    assert ranking.top()[1] == RankedClimb(2, "At Base Camp", 300, 0)
    ranking.close()


def test_operator_setup_and_input_route_through_climb_controller():
    clock = Clock()
    game = create_game(controller=partial(ClimbGame, clock=clock))
    console = ClimbConsole(game)
    assert console.execute("team 5 Trail Blazers")
    assert console.execute("start")
    assert game.team_name == "Trail Blazers"
    assert console.execute("buzz 5")
    assert game.round.player.seat_id == 5
    assert console.execute(f"answer {game.round.question['answer']}")
    assert game.progress == 1
    assert console.execute("pause")
    clock.advance(50)
    assert game.elapsed_time() == 0
    assert console.execute("resume")
    assert game.phase_deadline == clock() + 30
    assert not console.execute("quit")



def test_vision_reopens_after_hint_and_after_scoring():
    class Vision:
        def __init__(self):
            self.seats = ()

        def close_buzz(self):
            self.seats = ()

        def open_buzz(self, seats):
            self.seats = seats

    vision = Vision()
    game = create_game(vision=vision, controller=ClimbGame)
    start(game, name="Team Rocket")
    assert game.team_address == "Team Rocket"
    assert vision.seats == (1, 2, 3, 4)
    assert game.buzz(1)
    assert vision.seats == ()
    assert game.answer(judgment=False)
    assert vision.seats == (1, 2, 3, 4)
    assert game.buzz(3)
    assert game.answer(judgment=True)
    assert vision.seats == (1, 2, 3, 4)
    assert game.buzz(2)



def heard(game, value=None, *, kind="answer", text="spoken response", window_id=None):
    return HeardAnswer(game.round.player.seat_id, kind, value, text, 1.0, "parser", 0.2,
                       window_id=game.answer_window if window_id is None else window_id)


def test_spoken_team_name_is_previewed_before_confirmation_and_start():
    lines = []
    game = ClimbGame(emit=lambda event, **data: lines.append(data["text"]) if event == "say" else None)
    console = ClimbConsole(game)
    request = Event()
    console._name_request = request
    console._intro_results.put((request, "First Guess"))
    console.poll_introductions()
    assert game.heard_team_name == "First Guess"
    assert game.team_name == ""
    console.execute("start")
    assert game.state is GameState.INTRODUCE
    console.execute("players 5")
    console.execute("confirm")
    assert game.heard_team_name is None
    assert game.team_name == "First Guess"
    assert lines == ["Nice to meet you, Team First Guess! You'll climb three mountains together. "
                     "Raise your hand when you're ready to answer."]
    console.execute("team 5 Better Name")
    console.execute("start")
    assert game.team_name == "Better Name"
    assert game.eligible_seats() == (1, 2, 3, 4, 5)


def test_spoken_answer_only_scores_after_confirmation_and_keeps_clock_running():
    clock = Clock()
    game = ClimbGame(clock=clock)
    console = ClimbConsole(game)
    start(game)
    assert game.buzz(1)
    clock.advance(4)
    assert console.receive_answer(heard(game, game.round.question["answer"]))
    assert game.phase_deadline - clock() == 6
    assert game.state is GameState.REVIEW
    assert game.progress == 0
    clock.advance(3)
    game.update()
    assert game.state is GameState.REVIEW
    assert game.phase_deadline - clock() == 3
    assert game.elapsed_time() == 7
    console.execute("confirm")
    assert game.progress == 1
    assert game.answer_review is None



def test_answer_review_expires_when_the_question_clock_runs_out():
    clock = Clock()
    game = ClimbGame(clock=clock)
    console = ClimbConsole(game)
    start(game)
    assert game.buzz(1)
    clock.advance(4)
    assert console.receive_answer(heard(game, game.round.question["answer"]))
    clock.advance(6)
    console.execute("confirm")
    assert game.progress == 0
    assert game.answer_review is None
    assert game.retry
    assert game.phase_deadline == clock() + HINT_CHANCE_SECONDS


def test_wrong_feedback_names_the_manually_corrected_number():
    events = []
    game = ClimbGame(emit=lambda event, **data: events.append((event, data)))
    console = ClimbConsole(game)
    start(game)
    assert game.buzz(1)
    assert console.receive_answer(heard(game, 112, text="ten or four"))
    console.execute("answer -14.125")
    assert ("answer_feedback", {"correct": False, "value": -14.125}) in events
    assert game.retry


def test_rejected_or_unparsed_input_does_not_consume_an_attempt():
    clock = Clock()
    game = ClimbGame(clock=clock)
    console = ClimbConsole(game)
    start(game)
    assert game.buzz(1)
    original_window = game.answer_window
    clock.advance(2)
    assert console.receive_answer(heard(game, kind="unparsed", text="I think it's..."))
    console.execute("confirm")
    assert game.state is GameState.REVIEW
    clock.advance(3)
    console.execute("reject")
    assert game.state is GameState.JUDGE
    assert game.phase_deadline == clock() + 5
    assert not console.receive_answer(heard(game, 123, window_id=original_window))
    assert console.receive_answer(heard(game, kind="dont_know", text="I don't know"))
    assert not game.retry
    console.execute(f"answer {game.round.question['answer']}")
    assert game.progress == 1
    assert not game.retry


def test_overall_deadline_expires_during_answer_review():
    clock = Clock()
    game = ClimbGame(clock=clock)
    console = ClimbConsole(game)
    start(game)
    assert game.buzz(2)
    assert console.receive_answer(heard(game, game.round.question["answer"]))
    clock.advance(300)
    console.execute("confirm")
    assert game.result is not None and not game.result.completed
    assert game.progress == 0
    assert game.answer_review is None



@pytest.mark.parametrize("second_failure", ["wrong", "timeout"])
def test_final_question_miss_speaks_solution_with_frozen_timers(second_failure):
    clock = Clock()
    events = []
    pending = False

    def emit(event, **data):
        nonlocal pending
        if event in ("say", "answer_feedback"):
            pending = True
        events.append((event, data))

    game = ClimbGame(clock=clock, emit=emit, is_speaking=lambda: pending)
    start(game)
    pending = False
    game.update()
    pending = False
    game.update()
    question = game.round.question
    assert game.buzz(1)
    pending = False
    game.update()
    assert game.answer(judgment=False)
    pending = False
    game.update()
    if second_failure == "wrong":
        assert game.buzz(1)
        pending = False
        game.update()
        assert game.answer(-14)
        assert game.worked_solution is None
        elapsed_before_feedback = game.elapsed_time()
        clock.advance(2)
        game.update()
        assert game.elapsed_time() == elapsed_before_feedback + 2
        pending = False
        game.update()
    else:
        clock.advance(HINT_CHANCE_SECONDS)
        game.update()
    assert game.state is GameState.SOLUTION
    assert game.round.question is question
    assert game.phase_deadline is None
    assert game.worked_solution.answer == f"{question['answer']:g} {question['unit']}".strip()
    assert game.worked_solution.steps == tuple(question["solution"])
    assert any(event == "say" and f"The answer is {question['answer']:g}" in data["text"]
               and question["solution"][0] in data["text"] for event, data in events)
    elapsed = game.elapsed_time()
    clock.advance(100)
    game.update()
    assert game.elapsed_time() == elapsed
    assert game.state is GameState.SOLUTION
    pending = False
    game.update()
    assert game.state is GameState.ASK
    assert game.round.question is not question
    assert game.worked_solution is None
    assert game.round.question["difficulty"] == question["difficulty"]
    assert game.elapsed_time() == elapsed


def test_countdown_uses_one_beep_per_second_and_remains_silent_during_speech():
    clock = Clock()
    beeps = []
    pending = False
    game = ClimbGame(clock=clock, is_speaking=lambda: pending,
                     emit=lambda event, **data: beeps.append(clock()) if event == "countdown_beep" else None)
    start(game)
    # Bring both clocks into the last five seconds, offset by a fraction of a second.
    game.game_deadline = clock() + 5.3
    game.phase_deadline = clock() + 5
    game.update()
    game.update()
    assert len(beeps) == 1
    clock.advance(1)
    game.update()
    assert len(beeps) == 2
    pending = True
    game.update()
    before = game.elapsed_time()
    clock.advance(2)
    game.update()
    assert len(beeps) == 2
    assert game.elapsed_time() == before + 2
    pending = False
    game.update()
    assert len(beeps) == 3
    clock.advance(1)
    game.update()
    assert len(beeps) == 4


def test_manual_pause_excludes_only_the_operator_pause_during_ordinary_speech():
    clock = Clock()
    pending = False
    game = ClimbGame(clock=clock, is_speaking=lambda: pending)
    start(game)
    clock.advance(3)
    pending = True
    game.update()
    clock.advance(5)
    assert game.pause()
    clock.advance(2)
    pending = False
    game.update()
    clock.advance(4)
    assert game.resume()
    assert game.elapsed_time() == 8
    assert game.phase_deadline - clock() == 22


def test_clear_rankings_is_separate_from_resetting_game():
    ranking = ClimbRanking(":memory:")
    ranking.record("First", 200, 5)
    game = ClimbGame(ranking=ranking)
    console = ClimbConsole(game)
    start(game)
    episode = game.round
    assert console.execute("clear rankings")
    assert ranking.top() == []
    assert game.rankings_revision == 1
    assert game.round is episode
    ranking.close()
