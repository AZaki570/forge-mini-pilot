# Forge

Plain-English questions about ICU data. Two independent agents write code, a sandbox runs it,
and a plain-code referee only shows a number when both agree and it passes sanity checks.

Real patient data only through the Azure project.

Setup:

    pip install -r requirements.txt
    cp .env.example .env    # then fill in ONE provider

Ask a question, or score the 12 benchmark questions (`--fake` uses known-correct code, no LLM):

    python3 pilot.py "How many patients were on mechanical ventilation at any point during their ICU stay?" [--fake] [--yes]
    python3 score.py [--fake]
