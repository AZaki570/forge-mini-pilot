from .syntax import validate_syntax
from .semantic import validate_semantics
from .safety import validate_safety


def validate_sql(sql: str, *, allow_set_operations: bool = False) -> dict:
    """
    Run all SQL validation stages.

    Returns immediately when a stage fails.
    """

    checks = (
        ("syntax", validate_syntax),
        ("safety", lambda q: validate_safety(q, allow_set_operations=allow_set_operations)),
        ("semantic", validate_semantics),
    )

    for stage, validator in checks:
        result = validator(sql)

        if not result["valid"]:
            return {
                "valid": False,
                "stage": stage,
                "error": result["error"],
            }

    return {
        "valid": True,
        "stage": "complete",
        "error": None,
        "sql": sql,
    }
