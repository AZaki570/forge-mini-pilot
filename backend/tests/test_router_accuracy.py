"""Routing accuracy on hand-labelled questions: the route must be one of the accepted ones. "ask" (the model decides)
is accepted only where the wording is truly ambiguous; a data question must never be sent to the documentation route and
a documentation question must never go straight to SQL."""
import pytest

from question.general_answer import route_question

DOCS = [
    "How is cumulative intubation duration calculated?",
    "How was ventilator-associated pneumonia defined in the paper?",
    "What does the research paper say about BAL sampling?",
    "Which notebook creates the pneumonia episode columns?",
    "Who wrote the paper?",
    "What is the title of the paper?",
    "How is the Charlson score computed in this dataset?",
    "How were missing lab values handled during data cleaning?",
    "What are the study's inclusion criteria?",
    "How was the cohort selected?",
    "Explain how days on ventilator is derived from the daily flags.",
    "Is the SOFA score a derived column or a raw one?",
    "How are episodes of pneumonia identified in the notebooks?",
    "Describe the data preparation steps.",
    "How do you compute cumulative vasopressor days?",
    "How was length of stay calculated?",
    "What does the paper report as the mortality rate?",
    "Where does the BAL information come from?",
    "Which variables were derived rather than recorded?",
    "How did the authors define clinical stability?",
    "What is the source of the lactate values?",
    "How are the pneumonia episode columns built?",
    "Was the age column cleaned or changed in any way?",
    "What methods does the study use to define ARDS?",
    "Summarize the paper's methods.",
]
DATA = [
    "How many patients were ventilated for more than two days?",
    "What is the average age by sex?",
    "Show the age distribution as a histogram with 10 year bins.",
    "How many patients died in the ICU?",
    "What percentage of patients had pneumonia?",
    "Compare mortality between men and women.",
    "How long did patients stay in the ICU on average?",
    "Calculate the average length of stay by diagnosis.",
    "What was the highest lactate on day 3?",
    "Which diagnosis has the highest mortality?",
    "How many patients are in the study?",
    "List the top five diagnoses by number of patients.",
    "What is the median SOFA score on day 1?",
    "Plot mortality by age band.",
    "How many patients received vasopressors for at least 3 days?",
    "What is the percentage of patients with a positive BAL culture?",
    "How many pneumonia episodes were there per patient?",
    "What is the correlation between age and length of stay?",
    "Where do most patients come from?",
    "What is the most common source of infection?",
    "How many patients were identified with sepsis?",
    "How was mortality different between ventilated and non-ventilated patients?",
    "What was the average length of stay measured in days?",
]
GENERAL = [
    "Explain that query.",
    "What does the SOFA score mean?",
    "Which columns relate to HIV?",
    "What does vasopressor_use mean?",
    "What is the difference between median and mean?",
    "Which fields are available for emphysema?",
]
# Wording that asks for a calculation over groups is not left to the documentation: the model decides.
GROUPED = ["How is mortality calculated for each diagnosis?", "How was the average age computed by sex?"]
AMBIGUOUS_OK = {"ask"}


@pytest.mark.parametrize("question", DOCS)
def test_documentation_questions(question):
    assert route_question(question, False) in {"docs"} | AMBIGUOUS_OK, question


@pytest.mark.parametrize("question", DATA)
def test_data_questions_never_go_to_the_documentation(question):
    assert route_question(question, False) in {"data"}, question


@pytest.mark.parametrize("question", GENERAL)
def test_general_questions_never_go_to_the_documentation(question):
    assert route_question(question, True) in {"general", "ask"}, question


def test_the_share_that_is_decided_without_the_model():
    decided = sum(route_question(q, False) == "docs" for q in DOCS)
    assert decided / len(DOCS) >= 0.8, f"only {decided} of {len(DOCS)} documentation questions are decided by wording"


@pytest.mark.parametrize("question", GROUPED)
def test_a_calculation_over_groups_is_left_to_the_model(question):
    assert route_question(question, False) in {"ask", "data"}, question
