"""Checks for analytical failure patterns found during local evaluation."""

import json
import unittest
from unittest.mock import patch

from backend.llm_checker.agent import analytical_problem, check_question, build_checker_context, category_projection
from backend.sql_agent.tools.execution import run_sql


class CheckerAnalysisTests(unittest.TestCase):
    def test_ranked_category_projection_preserves_result(self):
        sql = (
            "SELECT sex, AVG(age_years) AS average_age "
            "FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients) AS p "
            "GROUP BY sex ORDER BY average_age DESC LIMIT 1"
        )
        original = run_sql(sql)
        projected = run_sql(category_projection(
            "Which sex category has the highest average age?", sql
        ))
        self.assertEqual(original["status"], "success")
        self.assertEqual(projected["status"], "success")
        self.assertEqual(projected["columns"], ["sex"])
        self.assertEqual(projected["rows"][0]["sex"], original["rows"][0]["sex"])
        self.assertEqual(category_projection("Show age by sex", sql), sql)

    def test_repeated_attributes_require_patient_grain(self):
        self.assertIsNotNone(analytical_problem(
            "What is the average age of the patients?",
            "SELECT AVG(age_years) FROM patients",
        ))
        self.assertIsNotNone(analytical_problem(
            "What is the median ICU length of stay for trauma patients?",
            "SELECT MEDIAN(icu_length_of_stay_days) FROM patients "
            "WHERE primary_diagnosis_category = 'Trauma'",
        ))
        self.assertIsNone(analytical_problem(
            "What is the average age of the patients?",
            "SELECT AVG(age_years) FROM (SELECT DISTINCT patient_id, age_years FROM patients)",
        ))

    def test_patient_days_and_patients_are_distinct(self):
        self.assertIsNotNone(analytical_problem(
            "How many patient-days involved fever?",
            "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE highest_temp_c > 39",
        ))
        self.assertIsNotNone(analytical_problem(
            "How many patients had fever?",
            "SELECT COUNT(*) FROM patients WHERE highest_temp_c > 39",
        ))
        self.assertIsNone(analytical_problem(
            "How many patient-days involved fever?",
            "SELECT COUNT(*) FROM patients WHERE highest_temp_c > 39",
        ))

    def test_daily_average_is_permitted(self):
        self.assertIsNone(analytical_problem(
            "What was the average temperature on day 1?",
            "SELECT AVG(highest_temp_c) FROM patients WHERE icu_day = 1",
        ))

    def test_patient_percentage_rejects_daily_numerator(self):
        self.assertIsNotNone(analytical_problem(
            "Among ventilated patients what percentage died?",
            "SELECT 100.0 * SUM(in_hospital_death) / COUNT(DISTINCT patient_id) "
            "FROM patients WHERE mechanical_ventilation = 1",
        ))

    def test_context_preserves_dictionary_levels_and_labels(self):
        context = json.loads(build_checker_context())
        fields = {entry["variable"]: entry for entry in context["dictionary"]}
        self.assertEqual(fields["age_years"]["level"], "Patient")
        self.assertIn("Inpatient rehabilitation", fields["icu_discharge_location"]["units_or_values"])

    def test_retry_uses_feedback_and_never_gold_answers(self):
        bad = {
            "analysis": "Count patients with fever.", "status": "candidate",
            "sql": "SELECT COUNT(*) FROM patients WHERE highest_temp_c > 39",
            "grain": "patient", "unit": "patients",
        }
        good = dict(bad, sql="SELECT COUNT(DISTINCT patient_id) FROM patients WHERE highest_temp_c > 39")
        replies = iter([bad, good, {"approved": True}])
        calls = []
        def model(system, message):
            calls.append(message)
            self.assertNotIn("gold_answer", message)
            return json.dumps(next(replies))
        with patch("backend.llm_checker.agent.run_sql", return_value={
            "status": "success", "rows": [{"n": 7}], "columns": ["n"], "truncated": False,
        }):
            result = check_question("How many patients had fever?", model)
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.attempts, 2)
        self.assertIn("COUNT(DISTINCT patient_id)", json.loads(calls[1])["feedback"])


if __name__ == "__main__":
    unittest.main()
