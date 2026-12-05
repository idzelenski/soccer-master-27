from __future__ import annotations

import pytest

from app.main import _execute_values


class RecordingConnection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

    def execute(self, query: str, params: tuple) -> None:
        self.calls.append((query, params))


def test_execute_values_sends_one_statement_per_bounded_page() -> None:
    conn = RecordingConnection()
    rows = [(1, "a"), (2, "b"), (3, "c"), (4, "d"), (5, "e")]

    changed = _execute_values(
        conn,
        "INSERT INTO sample (number, label) VALUES ",
        " ON CONFLICT DO NOTHING",
        rows,
        page_size=2,
        casts=("::int", "::text"),
    )

    assert changed == 5
    assert len(conn.calls) == 3
    assert [len(params) for _, params in conn.calls] == [4, 4, 2]
    assert [params for _, params in conn.calls] == [
        (1, "a", 2, "b"),
        (3, "c", 4, "d"),
        (5, "e"),
    ]
    assert all("::int" in query and "::text" in query for query, _ in conn.calls)
    assert all(query.endswith(" ON CONFLICT DO NOTHING") for query, _ in conn.calls)


def test_execute_values_empty_input_is_a_noop() -> None:
    conn = RecordingConnection()

    assert _execute_values(conn, "INSERT INTO sample VALUES ", "", []) == 0
    assert conn.calls == []


@pytest.mark.parametrize(
    ("rows", "page_size", "casts"),
    [
        ([(1, 2), (3,)], 10, None),
        ([(1,)], 0, None),
        ([(1, 2)], 10, ("::int",)),
    ],
)
def test_execute_values_rejects_invalid_batches(rows, page_size, casts) -> None:
    conn = RecordingConnection()

    with pytest.raises(ValueError):
        _execute_values(
            conn,
            "INSERT INTO sample VALUES ",
            "",
            rows,
            page_size=page_size,
            casts=casts,
        )
