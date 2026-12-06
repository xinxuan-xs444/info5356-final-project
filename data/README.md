# Survey data (December 2, 2026 event)

Anonymized responses from the paper survey that students filled out after playing
Quizzy Mini's Mountain Climb. No names, ages or other personal data were collected.

| File | Contents |
| --- | --- |
| `survey_responses.csv` | Front page: 17 RoSAS items rated 1-7, one row per student (n = 10). |
| `survey_back_page.csv` | Back page: the RoSAS item "Organic" (1-7) and two learning questions (1-5), n = 7. |
| `analyze_survey.py` | Reproduces every statistic in the report (`pip install numpy scipy`). |

Learning questions:
- **Q1** "I can use a strategy I practiced in Quizzy Mini to solve a new math problem of the same type."
- **Q2** "Quizzy Mini's hints helped me figure out the steps in solving a math problem."

Coding notes:
- Back pages could not all be matched to front pages, so they are stored in a separate file
  with their own sheet IDs. Three back pages are missing.
- An empty cell is a missing answer (one student wrote "?" for *Competent*).
- A mark placed between two scale points is coded as the midpoint (for example 3.5).
- One sheet has two marks for *Awful* (a light 1 and a dense 3); it is coded 3.

Robot outputs from the same event (vision and motion event logs) are in `quizzy-mini/logs/`.
