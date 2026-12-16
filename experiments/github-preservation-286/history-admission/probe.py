"""Compare installed history admission across single-row synthetic legacy stores."""

import json

from test_operational_maintenance.test_native_admission import (
    NativeInstallationInspectionTests,
)

TRACE = (
    "INSERT INTO trace (id, name, flow_id, status, start_time, total_latency_ms, total_tokens) "
    "VALUES ('trace', 'Fixture', 'flow', 'ok', '2026-01-01', 1, 0)"
)
JOB = (
    "INSERT INTO job (job_id, flow_id, user_id, type, status, created_timestamp) "
    "VALUES ('job', 'flow', 'owner', 'workflow', 'completed', '2026-01-01')"
)


def observe(statements):
    """Run the pinned production inspector without mutation permission."""
    fixture = NativeInstallationInspectionTests()
    fixture.setUp()
    try:
        for statement in statements:
            fixture.connection.execute(statement)
        fixture.connection.execute("PRAGMA query_only=ON")
        rows_before = fixture.connection.total_changes
        report = fixture.inspector.inspect(fixture.connection)
        if fixture.connection.total_changes != rows_before:
            raise RuntimeError("The read-only inspection changed fixture rows")
        return report.status, report.refusal.value if report.refusal else None
    finally:
        fixture.doCleanups()


def run():
    cases = {
        "message_and_trace_summary": (TRACE,),
        "span_without_payload": (
            TRACE,
            "INSERT INTO span (id, name, trace_id, span_type, status, start_time, "
            "latency_ms, span_kind) VALUES "
            "('span', 'Fixture', 'trace', 'chain', 'ok', '2026-01-01', 1, 'INTERNAL')",
        ),
        "vertex_build_without_payload": (
            "INSERT INTO vertex_build (build_id, id, flow_id, timestamp, valid) "
            "VALUES ('build', 'vertex', 'flow', '2026-01-01', 1)",
        ),
        "completed_job_without_payload": (JOB,),
        "completed_job_with_text_event": (
            JOB,
            """UPDATE job SET result =
            '{"outputs":[{"component_id":"output","type":"text","status":"completed",
                          "content":"Synthetic user history"}]}' WHERE job_id = 'job'""",
        ),
    }
    results = {name: observe(statements) for name, statements in cases.items()}
    refusal = ("refused", "secret_configuration_unclassified")
    expected = dict.fromkeys(cases, refusal)
    expected["message_and_trace_summary"] = ("admitted", None)
    if results != expected:
        raise RuntimeError(json.dumps(results, sort_keys=True))
    print(json.dumps(results, sort_keys=True))


if __name__ == "__main__":
    run()
