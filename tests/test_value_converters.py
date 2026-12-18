import pytest

from datasette.app import Datasette
from datasette.default_value_converters import ParseNumberConverter


@pytest.mark.parametrize(
    "value,expected",
    [
        ("9,007,199,254,740,993", 9007199254740993),
        ("$9,007,199,254,740,993.00", 9007199254740993),
        ("9.007199254740993e15", 9007199254740993),
        ("9223372036854775807", 2**63 - 1),
        ("(9,223,372,036,854,775,808)", -(2**63)),
        ("($1,234.50)", -1234.5),
        ("7.5%", 7.5),
    ],
)
def test_parse_number(value, expected):
    result = ParseNumberConverter().convert(value, {})
    assert result == expected
    assert type(result) is type(expected)


@pytest.mark.parametrize(
    "value",
    [
        "9223372036854775808",
        "-9223372036854775809",
        "1e1000",
        "9" * 310 + ".5",
        "NaN",
        "invalid",
    ],
)
def test_parse_number_invalid(value):
    with pytest.raises(ValueError):
        ParseNumberConverter().convert(value, {})


async def test_parse_number_bulk_update():
    ds = Datasette()
    ds.root_enabled = True
    db = ds.add_memory_database("parse_number")
    await db.execute_write("create table items (id integer primary key, value)")
    await db.execute_write(
        "insert into items values (1, '9,007,199,254,740,993'), (2, '9223372036854775808')"
    )
    response = await ds.client.post(
        "/parse_number/items/-/bulk-update",
        json={
            "confirm_all_rows": True,
            "operations": [
                {
                    "column": "value",
                    "op": "convert",
                    "converter": "parse_number",
                    "on_error": "keep",
                }
            ],
        },
        actor={"id": "root"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 1
    rows = (await db.execute("select value, typeof(value) from items order by id")).rows
    assert [tuple(row) for row in rows] == [
        (9007199254740993, "integer"),
        ("9223372036854775808", "text"),
    ]
