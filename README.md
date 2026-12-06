# Quizzy Mini's Mountain Climb

A cooperative math review game for middle-school students, hosted by a
[Reachy Mini](https://github.com/pollen-robotics/reachy_mini) robot.
Final project for INFO 5356: Introduction to Human-Robot Interaction (Cornell Tech, Fall 2026).

Team: Vishnupriya Rayaprolu, Xinxuan Shen, Isaiah Zhou, Alex Bao.

One team of four or five students has five minutes to answer two easy, two medium and one hard
problem (unit rates, percents, ratios). Students raise a hand to buzz in and answer aloud.
The robot reads the questions, looks at the student it calls on, judges the answer, and gives a
hint and a worked solution after mistakes. A game window shows the team's climb up a mountain.

- Demo video (recorded at the event): https://drive.google.com/file/d/1s9dAR1JgBufTHIfxuNuCmh5HG5moJ_ab/view

## Repository layout

| Path | Contents |
| --- | --- |
| `quizzy-mini/main.py` | Launcher: connects the game, vision, speech and robot motion |
| `quizzy-mini/game/` | Game state machine (`climb.py`), leaderboard, question bank (`questions.json`) |
| `quizzy-mini/vision/` | Hand-raise detection with YOLO pose and seat zones |
| `quizzy-mini/speech/` | Text-to-speech, speech-to-text and answer parsing |
| `quizzy-mini/robot_motion.py` | Head and antenna motion with safety limits |
| `quizzy-mini/climb_window.py` | Player-facing game window (mountain, clock, question, rankings) |
| `quizzy-mini/operator_ui/` | Operator window and [operator guide](quizzy-mini/operator_ui/OPERATOR_CONSOLE_GUIDE.md) |
| `quizzy-mini/logs/` | Robot outputs from the December 2 event (vision and motion event logs) |
| `data/` | Anonymized survey data and analysis script |
| `fabrication/` | 3D-printing and laser-cutting files |

## Setup

Requirements: Python 3.10 or newer, a laptop with a speaker and microphone, and (for the full
game) a Reachy Mini on the same Wi-Fi network.

```bash
git clone https://github.com/xinxuan-xs444/info5356-final-project.git
cd info5356-final-project
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-vision.txt -r requirements-speech.txt -r requirements-robot.txt
pip install reachy-mini              # only needed to run on the real robot
```

Speech uses the OpenAI API when a key is available. Create a file named `.env` in the repository root with:

```
OPENAI_API_KEY=your-key-here
```

Without a key or a network connection, the game falls back to local Whisper for speech
recognition and to the operating system's voice for speech output.

## Run without a robot

```bash
python quizzy-mini/main.py --keyboard-only
```

This runs the full game from the terminal with operator commands (`intro`, `team 4 Peak Seekers`,
`start`, `buzz 2`, ...), so you can rehearse the rules without any hardware.

## Run on Reachy Mini

1. Turn on the robot and note its IP address (for example `192.168.8.105`).
2. Seat the players in a row or arc facing the robot, inside the camera's view.
3. Calibrate the seats once per group size (press `c` to calibrate, `s` to save, then quit):

   ```bash
   cd quizzy-mini
   python -m vision.demo --source reachy --host 192.168.8.105 --players 4 --seats seats-4.json
   cd ..
   ```

4. Start the game:

   ```bash
   python quizzy-mini/main.py --host 192.168.8.105 --seats quizzy-mini/seats-4.json
   ```

5. Three windows open: the game window (show this one to the players), the operator window and
   the camera preview. Follow the [operator guide](quizzy-mini/operator_ui/OPERATOR_CONSOLE_GUIDE.md):
   confirm the team name, press start, and confirm each transcribed answer. If the camera misses
   a raised hand, enter `buzz SEAT`.

Each session writes its event logs to `quizzy-mini/logs/`.

## Tests

```bash
pip install pytest
pytest quizzy-mini
```
