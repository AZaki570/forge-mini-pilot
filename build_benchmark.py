"""Builds benchmark.csv: test questions with answers verified in pandas.

Each question has gold_code that sets a variable called `answer`.
Run: python build_benchmark.py
"""
import pandas as pd

DATA_PATH = "data/icu_synthetic_patient_days.csv"

QUESTIONS = [
    {
        "id": "Q01",
        "trap": "people vs days",
        "question": "How many patients were on mechanical ventilation at any point during their ICU stay?",
        "gold_code": "answer = df.loc[df.mechanical_ventilation == 1, 'patient_id'].nunique()",
    },
    {
        "id": "Q02",
        "trap": "repeated patient info",
        "question": "What is the average age of the patients?",
        "gold_code": "answer = round(df.drop_duplicates('patient_id').age_years.mean(), 1)",
    },
    {
        "id": "Q03",
        "trap": "several steps",
        "question": "How many patients who were ever ventilated were discharged to inpatient rehab?",
        "gold_code": (
            "vent_ids = df.loc[df.mechanical_ventilation == 1, 'patient_id'].unique()\n"
            "patients = df.drop_duplicates('patient_id')\n"
            "answer = int(((patients.patient_id.isin(vent_ids)) & "
            "(patients.icu_discharge_location == 'Inpatient rehabilitation')).sum())"
        ),
    },
    {
        "id": "Q04",
        "trap": "repeated patient info",
        "question": "What percentage of patients died in the hospital?",
        "gold_code": "answer = round(100 * df.drop_duplicates('patient_id').in_hospital_death.mean(), 1)",
    },
    {
        "id": "Q05",
        "trap": "people vs days",
        "question": "Which admission diagnosis category has the highest in-hospital mortality rate?",
        "gold_code": (
            "patients = df.drop_duplicates('patient_id')\n"
            "answer = patients.groupby('primary_diagnosis_category').in_hospital_death.mean().idxmax()"
        ),
    },
    {
        "id": "Q06",
        "trap": "repeated patient info",
        "question": "What is the median ICU length of stay in days for sepsis patients?",
        "gold_code": (
            "patients = df.drop_duplicates('patient_id')\n"
            "answer = float(patients.loc[patients.primary_diagnosis_category == 'Sepsis', "
            "'icu_length_of_stay_days'].median())"
        ),
    },
    {
        "id": "Q07",
        "trap": "blanks",
        "question": "What was the average highest lactate on ICU day 1?",
        "gold_code": "answer = round(df.loc[df.icu_day == 1, 'highest_lactate_mmol_l'].mean(), 2)",
    },
    {
        "id": "Q08",
        "trap": "ever + blanks",
        "question": "How many patients ever had a lactate above 4 mmol/L?",
        "gold_code": "answer = df.loc[df.highest_lactate_mmol_l > 4, 'patient_id'].nunique()",
    },
    {
        "id": "Q09",
        "trap": "blanks",
        "question": "On ventilated days, what was the average lowest PaO2/FiO2 ratio?",
        "gold_code": (
            "answer = round(df.loc[df.mechanical_ventilation == 1, "
            "'lowest_pao2_fio2_ratio'].mean(), 1)"
        ),
    },
    {
        "id": "Q10",
        "trap": "day filter",
        "question": "How many patients received vasopressors on their first ICU day?",
        "gold_code": "answer = int(df.loc[df.icu_day == 1, 'vasopressor_use'].sum())",
    },
    {
        "id": "Q11",
        "trap": "days on purpose",
        "question": "How many patient-days had a lowest MAP below 65 mmHg?",
        "gold_code": "answer = int((df.lowest_map_mmhg < 65).sum())",
    },
    {
        "id": "Q12",
        "trap": "names",
        "question": "Among patients who needed pressors at any point, what percentage died?",
        "gold_code": (
            "pressor_ids = df.loc[df.vasopressor_use == 1, 'patient_id'].unique()\n"
            "patients = df.drop_duplicates('patient_id')\n"
            "answer = round(100 * patients.loc[patients.patient_id.isin(pressor_ids), "
            "'in_hospital_death'].mean(), 1)"
        ),
    },
]


# What you get if you fall for the trap (computed separately, for reference)
WRONG_IF_TRAPPED = {
    "Q01": "110 (counted ventilator days)",
    "Q02": "63.6 (averaged over rows)",
    "Q04": "10.9 (averaged over rows)",
    "Q06": "6.0 (median over rows)",
    "Q07": "1.57 (blanks filled with 0)",
    "Q08": "10 (counted days, not patients)",
    "Q12": "42.3 (averaged over pressor days)",
}


def main():
    df = pd.read_csv(DATA_PATH)
    benchmark_rows = []
    for question_entry in QUESTIONS:
        scope = {"df": df, "pd": pd}
        exec(question_entry["gold_code"], scope)
        benchmark_rows.append({
            **question_entry,
            "gold_answer": scope["answer"],
            "wrong_if_trapped": WRONG_IF_TRAPPED.get(question_entry["id"], ""),
        })
        print(f"{question_entry['id']}  {scope['answer']!s:<14} {question_entry['question']}")
    pd.DataFrame(benchmark_rows).to_csv("backend/forge/benchmark.csv", index=False)
    print(f"\nSaved {len(benchmark_rows)} questions to backend/forge/benchmark.csv")


if __name__ == "__main__":
    main()
