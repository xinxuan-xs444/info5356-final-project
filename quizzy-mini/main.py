"""Launch the integrated quiz or the keyboard-only simulation."""

import argparse
import json
import logging
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from queue import Empty, Queue

from game.game_controller import GameController
from operator_ui.operator_console import OperatorConsole

log = logging.getLogger(__name__)


class _Tee:
    """Mirrors writes to several streams (e.g. the real terminal + a log file)."""

    def __init__(self, *streams) -> None:
        self.streams = streams

    def write(self, data) -> None:
        for stream in self.streams:
            stream.write(data)

    def flush(self) -> None:
        for stream in self.streams:
            stream.flush()


def log_event(path, module: str, event: str, **data) -> None:
    """Append one line to the shared per-session JSONL log. No-op without a path.

    Same line shape as robot_motion.py/vision/service.py's _log_event, so a session's
    game, robot, and vision events can be read back as one combined, time-ordered log.
    """
    if not path:
        return
    try:
        with open(path, "a") as fh:
            fh.write(json.dumps({"event": event, "module": module, "t": time.monotonic(),
                                 "wall": time.time(), **data}) + "\n")
    except OSError:
        log.warning("Could not write to event log %s", path)


def terminal_output(event, **data) -> None:
    if event == "say":
        print(data["text"])
    elif event == "state":
        print(f"[{data['state']}]")
    elif event == "score":
        print(f"RED: {data['scores']['red']} | BLUE: {data['scores']['blue']}")
    elif event == "question":
        print(f"Difficulty: {data['difficulty'].title()}")


def create_game(*, speech=None, vision=None, robot=None, board=None,
                buzzes=None, answers=None, event_log=None) -> GameController:
    """Route controller events to the available adapters on the game thread."""
    def output(event, **data):
        log_event(event_log, "game", event, **data)
        if event == "question" and robot is not None:
            robot.look_neutral()
        if vision is not None and event in ("state", "reset"):
            vision.close_buzz()
            next_result(buzzes)
        if event in ("state", "reset", "answer_open"):
            next_result(answers)
        terminal_output(event, **data)
        if speech is not None:
            speech.handle_event(event, **data)
        if event == "buzz_open":
            # The camera is mounted on the head. Wait for the neutral move before opening vision.
            neutral = robot is None or robot.look_neutral()
            if vision is not None and neutral:
                vision.open_buzz(data["seats"])
            if robot is not None:
                robot.wiggle_antennas()
        elif event == "look_at_seat" and robot is not None:
            robot.look_at_seat(data["seat"])
        elif event == "score":
            if board is not None:
                board.update(data["scores"])
            if robot is not None:
                for team, score in data["scores"].items():
                    robot.set_score(team, score)
        elif event == "victory" and robot is not None:
            robot.celebrate_victory(data["team"])
        elif event == "reset":
            if board is not None:
                board.reset()
            if robot is not None:
                robot.reset()

    game = GameController(emit=output)
    if speech is not None:
        speech.question_provider = lambda: game.round.question if game.round else None
    return game


def next_result(results):
    if results is not None:
        try:
            return results.get_nowait()
        except Empty:
            pass
    return None


def start_adapter(name, start):
    try:
        return start()
    except Exception as error:
        log.warning("%s unavailable (%s). Keyboard controls are available.", name, error)
        return None


def start_vision(stack, mini, args, on_buzz):
    from vision import ReachyMiniSource, SeatMap, VisionService, WebcamSource, YoloPoseEstimator

    seats = SeatMap.load(args.seats)
    estimator = YoloPoseEstimator()
    source = ReachyMiniSource(mini) if mini is not None else WebcamSource(args.camera)
    try:
        service = VisionService(source, estimator, seats, on_buzz=on_buzz, event_log=args.events_path)
    except BaseException:
        source.close()
        raise
    stack.callback(service.stop)
    return service.start()


def run_integrated(args) -> None:
    from robot_motion import RobotMotion
    from speech import apply_answer, build_speech_service

    def connect_robot():
        from reachy_mini import ReachyMini

        # "network" for the wireless Reachy Mini (auto-detection picked localhost_only,
        # which only applies to the USB/Lite variant with a local reachy-mini-daemon).
        return stack.enter_context(ReachyMini(connection_mode="network"))

    def start_speech():
        service = build_speech_service(mini=mini, on_answer=answers.put)
        stack.callback(service.stop)
        return service.start()

    def start_board():
        from scoreboard import Scoreboard

        board = Scoreboard()
        stack.callback(board.close)
        return board

    buzzes, answers = Queue(), Queue()
    with ExitStack() as stack:
        mini = start_adapter("Reachy Mini", connect_robot)
        # Idle head motion would move the camera out of its calibrated position during buzzing.
        robot = stack.enter_context(RobotMotion(mini=mini, dry_run=mini is None,
                                               idle_interval=float("inf"), event_log=str(args.events_path)))
        board = start_adapter("Scoreboard", start_board)
        speech = start_adapter("Speech", start_speech)
        vision = start_adapter("Vision", lambda: start_vision(stack, mini, args, buzzes.put))
        game = create_game(speech=speech, vision=vision, robot=robot, board=board,
                           buzzes=buzzes, answers=answers, event_log=args.events_path)

        def poll_adapters():
            buzz = next_result(buzzes)
            if buzz is not None and not game.buzz(buzz.seat):
                vision.reopen()
            answer = next_result(answers)
            if answer is not None:
                apply_answer(game, answer)
            if board is not None:
                board.pump()

        OperatorConsole(game, on_tick=poll_adapters, speech=speech).run()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keyboard-only", action="store_true", help="run without hardware or audio")
    parser.add_argument("--seats", type=Path, default=Path(__file__).with_name("seats.json"),
                        help="path to the calibrated vision seat map")
    parser.add_argument("--camera", type=int, default=0, help="webcam index without Reachy Mini")
    parser.add_argument("--session", default=None,
                        help="label for this session's log files, e.g. a group ID (default: a timestamp)")
    args = parser.parse_args()

    session = args.session or time.strftime("%Y%m%d_%H%M%S")
    logs_dir = Path(__file__).with_name("logs")
    logs_dir.mkdir(exist_ok=True)
    args.events_path = logs_dir / f"{session}_events.jsonl"
    console_path = logs_dir / f"{session}_console.log"
    # Mirror everything printed (not just logging.* calls) into the session's console log,
    # so the saved transcript matches exactly what the operator saw on screen.
    console_file = open(console_path, "a", buffering=1)
    sys.stdout = _Tee(sys.stdout, console_file)
    sys.stderr = _Tee(sys.stderr, console_file)
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s")
    print(f"Logging this session to {console_path} and {args.events_path}")
    try:
        if args.keyboard_only:
            OperatorConsole(create_game(event_log=args.events_path)).run()
        else:
            run_integrated(args)
    except KeyboardInterrupt:
        print("\nGame console closed.")


if __name__ == "__main__":
    main()
