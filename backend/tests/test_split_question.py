"""Splitting a question with a separate follow-on request into parts (question/split_question.py): when it splits, when it must not, and what each part keeps from the main cohort sentence."""

from question.split_question import split_parts

Q3 = ("Identify all patients who received mechanical ventilation at least once during their ICU stay. Calculate the "
      "total number of ventilated days for each patient and categorize them into three groups: 1–2 days, 3–5 days, and "
      "6 or more days. For each group, calculate the number of unique patients, in-hospital mortality rate, average "
      "hospital length of stay, average daily lowest oxygen saturation during ventilated days, and percentage of "
      "patients who also received vasopressors on at least one ventilated day. Additionally, calculate the percentage "
      "of surviving patients discharged to each discharge location.")

Q1 = ("Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who received "
      "mechanical ventilation and vasopressors on the same day within their first three ICU days.\n\nGroup these "
      "patients by their primary diagnosis category and compare their in-hospital mortality rate, average ICU length of "
      "stay. Additionally, calculate the average change in serum creatinine between the first and last ICU days for "
      "each diagnosis category. Only include categories with at least five qualifying patients, and rank them by "
      "mortality rate in descending order.")


def test_a_trailing_additionally_request_becomes_its_own_part_that_keeps_the_cohort_sentence():
    main, follow = split_parts(Q3)
    assert main.startswith("Identify all patients who received mechanical ventilation")
    assert "Additionally" not in main and "surviving patients" not in main
    assert follow == ("Among patients who received mechanical ventilation at least once during their ICU stay, calculate the "
                      "percentage of surviving patients discharged to each discharge location.")


def test_a_follow_on_in_the_middle_leaves_the_rest_of_the_question_with_the_main_part():
    main, follow = split_parts(Q1)
    assert "serum creatinine" not in main and "Only include categories with at least five" in main
    assert follow == ("Among ICU patients aged 65 or older with an admission SOFA score of at least 8 who received mechanical "
                      "ventilation and vasopressors on the same day within their first three ICU days, calculate the average "
                      "change in serum creatinine between the first and last ICU days for each diagnosis category.")
    assert "Additionally" not in follow


def test_questions_without_a_long_follow_on_are_not_split():
    plain = "What is the average age for each sex?"
    assert split_parts(plain) == [plain]
    short = "Compare mortality by sex. Additionally, show the count."
    assert split_parts(short) == [short]  # fewer than eight words
    no_verb = "Compare mortality by sex. Additionally, the numbers should be rounded to one decimal place please."
    assert split_parts(no_verb) == [no_verb]
    first = "Additionally, calculate the percentage of patients who died in the hospital for each diagnosis category."
    assert split_parts(first) == [first]  # the first sentence is never the follow-on


def test_a_first_sentence_that_is_not_a_cohort_sentence_is_repeated_as_it_is():
    text = ("Compare mortality for each diagnosis category in the whole ICU population. Additionally, calculate the average "
            "length of stay for each discharge location of the patients.")
    main, follow = split_parts(text)
    assert follow.startswith("Compare mortality for each diagnosis category in the whole ICU population. Calculate the average")


def test_among_sentences_that_are_already_restrictions_and_acronyms_are_kept():
    text = ("Among adults aged 18 or older, report the mean SOFA score by sex. Additionally, calculate the SOFA score "
            "trend for each discharge location.")
    main, follow = split_parts(text)
    assert follow == "Among adults aged 18 or older, calculate the SOFA score trend for each discharge location."


Q1 = ("Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who received "
      "mechanical ventilation and vasopressors on the same day within their first three ICU days. Group these patients by "
      "their primary diagnosis category and compare their in-hospital mortality rate, average ICU length of stay, and "
      "average Charlson Comorbidity Index. Additionally, calculate the average change in serum creatinine between the "
      "first and last ICU days for each diagnosis category. Only include categories with at least five qualifying "
      "patients, and rank them by mortality rate in descending order.")


def test_a_follow_on_with_its_own_grouping_is_detected():
    from question.split_question import follow_on_has_own_grouping

    assert follow_on_has_own_grouping(Q3)  # 'each discharge location' is not what the main part groups by


def test_a_follow_on_that_reuses_the_main_grouping_is_not_split():
    from question.split_question import follow_on_has_own_grouping

    assert not follow_on_has_own_grouping(Q1)  # same 'diagnosis category', one table
    plural = Q1.replace("by their primary diagnosis category", "by diagnosis categories")
    assert not follow_on_has_own_grouping(plural)


def test_no_follow_on_or_no_grouping_phrase_means_no_up_front_split():
    from question.split_question import follow_on_has_own_grouping

    assert not follow_on_has_own_grouping("What is the average age for each sex?")
    assert not follow_on_has_own_grouping(
        "Calculate the mortality rate by sex. Additionally, report the overall average length of stay for all patients.")
    assert follow_on_has_own_grouping(
        "Calculate the mortality rate by sex. Additionally, report the average length of stay for each diagnosis category.")
