# Quizzy Mini Mountain Climb

## Launch

From the repository root, run the game with your robot's address and the seat map for this group.

```powershell
python quizzy-mini/main.py --host 192.168.8.105 --seats quizzy-mini/seats-4.json
```

The game window displays the team name, clock, climbing route, question, hint, and rankings. The separate operator window shows the stage, current question, and command feedback. The vision window shows calibrated seats and hand raises. The terminal logs robot and game activity. Use `--no-vision-preview` to hide that window or `--operator-terminal` to enter commands in the terminal.

Use a five-seat calibration for five-player hand detection. To create one, run the following from the `quizzy-mini` directory.

```powershell
python -m vision.demo --source reachy --host 192.168.8.105 --players 5 --seats seats-5.json
```

With everyone seated and visible, press `c` to calibrate and `s` to save. Quit the demo before launching the game with the new file.

## Start the climb

Quizzy asks for the team's name. The game window shows the name Quizzy heard, and the operator window shows it for review. Click **Confirm** or enter `confirm` to accept it. Enter `team 4 Peak Seekers` to replace it or `intro` to ask again. Use `players 5` to select five players. Quizzy greets the confirmed team. Once the name and player count are ready, click **Start climb** or enter `start` in the operator window.

Every group has five minutes. The clock starts after Quizzy finishes the opening instructions, as the first question begins. Two correct easy answers, two correct medium answers, and one correct hard answer reach the summit. Each climb advances one step per correct answer. All finished sessions appear in the local rankings, including timeouts at 5:00. Results sort by whole elapsed seconds, then by correct answers from most to fewest. Matching times and scores share a rank.

## Answer questions

1. After Quizzy finishes the question, players have 30 seconds to raise a hand. An accepted buzz stops that countdown. Once Quizzy calls on the team, a separate 10-second answer window starts. The overall game clock keeps running.
2. A wrong answer or an expired first window triggers a hint. The hint appears alongside the question. After Quizzy reads it, the team has 15 seconds for one final attempt.
3. After a failed final attempt, Quizzy gives the answer and explains the solution before asking another question at the same difficulty. If the game timer expires, Quizzy explains the unanswered question.

If vision misses a hand raise, enter `buzz SEAT`, for example `buzz 2`. The operator sees the transcript and the interpreted number before any spoken answer is scored. Click **Confirm** to submit it, **Reject** to listen again without using an attempt, or enter `answer NUMBER` to submit a correction. If no number was recognized, enter the number manually or reject the transcription. Use `correct` or `incorrect` to enter an operator judgment. Quizzy repeats the judged number with a short, calm response when it is incorrect. The worked solution replaces the question on the game screen while Quizzy explains it. Both clocks continue during operator review and ordinary speech. During play, the only automatic pause is while Quizzy reveals the answer and explains the solution. Only the timer closest to expiry beeps, once per second in its final five seconds. The tones play through Reachy Mini's speaker.

| Command | Action |
| --- | --- |
| `status` | Show the stage, climb progress, and elapsed time. |
| `pause` / `resume` | Freeze or resume the timers. |
| `skip` | Replace the current question at the same difficulty. |
| `reset` | Start setup for a new group and keep existing rankings. |
| `clear rankings` | Delete saved results. In the operator window, use **Reset rankings** and confirm. |
| `quit` | Close the game and release the robot and camera. |

To rehearse with the terminal only, run `python quizzy-mini/main.py --keyboard-only` from the repository root. Use the operator commands above to play without hardware.
