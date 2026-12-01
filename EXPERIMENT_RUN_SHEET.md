# Quizzy Mini's Math Showdown — Experiment Run Sheet

One copy of this per session. A "session" = one group of 4 (or 5) students playing one full game under **one** addressing condition (name *or* team-color — this is your study's independent variable, and your design is **between-groups**: each group only ever experiences one condition).

Survey content below is a placeholder — drop in your professor's actual pre/post instrument and I'll slot the real items into this sheet.

---

## 0. Session header (fill in before you start)

- Group ID: ______  Date/time: ______  Operator: ______
- Condition assigned to this group (circle one): **NAME** / **TEAM-COLOR**
- Running tally so far — Name sessions run: ___  Team-color sessions run: ___ (keep these roughly balanced)

---

## 1. Tech + condition setup (before participants arrive)

- [ ] Robot powered on, on the study WiFi, connects cleanly (`connection_mode="network"`)
- [ ] Scoreboard window open and visible to both teams
- [ ] Seat-zone calibration already locked in for this room — **do not recalibrate** unless the camera or chairs physically moved since last time
- [ ] Mic and speaker both tested today (`python -m speech.demo mic`, `python -m speech.demo say`)
- [ ] **Set today's addressing condition** — this is currently a manual code edit, not a flag, so do this carefully:
  - Open `game/game_controller.py`, find (around line 47):
    `self.addressing_mode = config.ADDRESSING_NAME`
  - For a **NAME** session: leave it as `config.ADDRESSING_NAME`
  - For a **TEAM-COLOR** session: change it to `config.ADDRESSING_TEAM`, save
  - ⚠️ Flag for the team: ask Xinxuan about adding an `ADDRESSING_MODE` setting in `config.py` (or a `--addressing name|team` launch flag) so this is a one-line, hard-to-miss change instead of editing game logic by hand before every session.
- [ ] Consent/assent paperwork for every student in the room already collected (per your professor's requirements) before you proceed

---

## 2. Welcome & instructions (spoken to the group, ~2 min)

Adjust wording to whatever reading level the group needs — keep it short either way.

> "Hi everyone! This is Quizzy, and today you're going to play a math quiz game together. You'll be in two teams, red and blue. When Quizzy asks a question, you'll have a little time to talk it over with your team. When you're ready, raise your hand — Quizzy will see you and call on you to answer out loud. If you're not sure, it's totally fine to say 'I don't know' or 'can you repeat that?' There's no wrong way to play — we're doing this as part of a research project to learn how kids and robots can play together, so just do your best and have fun. You can stop at any point if you want to. Any questions before we start?"

- [ ] Confirm everyone understands how to buzz in (raise hand) and answer (say it out loud)
- [ ] Answer questions, then move on

---

## 3. Pre-survey

- [ ] Hand out the pre-survey (professor's instrument — *paste the actual items here*)
- [ ] Collect every form before starting the game

---

## 4. Seating & names/teams

- Assign 4 seats, 2 per team (red / blue)
- **NAME condition:** operator runs `intro SEAT COLOR` per seat so Quizzy asks for the name by voice (type it manually if voice doesn't catch it — `player SEAT COLOR Name`)
- **TEAM-COLOR condition:** skip the voice intro — just register players directly (`player SEAT COLOR Name`). Names are kept in your own session log only; Quizzy never says them in this condition.

---

## 5. The game (~20–35 min, varies with how often teams miss)

Start: `python main.py`

Reference timing (from `config.py`): 20s to discuss after a question, 10s to answer once called on, 15s per buzz window, 5s to think after a hint, 2 "repeat please" requests honored per question. 20 questions in the bank; the game ends when the bank runs out or (if needed) whichever team is ahead wins.

Quizzy's script is fully automatic during play — the operator doesn't need to say anything except to handle a technical hiccup quietly. For reference, here's what it says at each step:

- Reads the question, then "Discuss for 20 seconds."
- "Buzz open!" to open the window
- Calls on whoever buzzed: "`{name}`, what's your answer?" (NAME condition) or "`Red team`, what's your answer?" (TEAM-COLOR condition)
- On a miss: a short neutral line ("Not quite." / "Close, but no." / etc.), then "`{Other}` team, buzz now to steal!"
- If both teams miss (teaching mode): a hint, then — if still missed — the worked solution read step by step, then a bonus mini-question worth 1 point
- Tie game: "Tie game! Sudden death: the next scoring answer wins."

### What Quizzy says when the game ends
- A team wins: **"`{Winner}` team wins!"** (e.g. "Red team wins!")
- Tied: **"The game ends in a draw."**

⚠️ **Gap to flag for the team:** there's currently no line after this that acknowledges *all* the kids regardless of outcome — the game just stops. For a study with K-12 participants, it's worth asking Xinxuan to add one neutral closing line said to everyone every time, e.g. *"Great job, everyone — you're all math champions today!"*, so no group ends the session on a flat "we lost." **Until that's added, the operator should say a line like this out loud immediately after Quizzy announces the result.**

---

## 6. Post-survey

- [ ] Hand out the post-survey (professor's instrument — *paste the actual items here*)
- [ ] Collect every form

---

## 7. Debrief (spoken, ~2 min)

> "Thank you so much for playing! This was part of a research project where we're studying different ways robots can talk to people while playing games. There are no wrong answers in what we're studying — you helped us a lot just by playing. Do you have any questions for us?"

- Keep the explanation general — avoid describing the specific name-vs-team-color comparison in a way that could leak to a group that hasn't played yet
- Answer questions, then return the group to their teacher/class

---

## 8. After the session (operator only)

- [ ] Log: group ID, date/time, condition, any technical issues, number of questions completed, final score
- [ ] File survey forms and any event/audio logs under the group ID only — never student names — for anything you actually analyze
- [ ] Leave seat/vision calibration as-is for the next group unless the room setup changed

**Automatic session logs:** launch with `python main.py --session GROUPID` (use the same
group ID from the header above) and two files are saved automatically under
`quizzy-mini/logs/`: `GROUPID_events.jsonl` (every robot move, vision buzz decision, and
game event — question asked, state changes, scores, final winner) and
`GROUPID_console.log` (the full operator-console transcript). Neither file is committed to
git (the `logs/` folder is gitignored) — copy them out to wherever you're keeping session
data before clearing space.
