"""Undo must retrace a successful series of writes in reverse order."""

import pytest

ROOT = {"id": "root"}
UPDATE = "/data/items/-/bulk-update"


@pytest.mark.parametrize("shadow_rowid", [False, True])
@pytest.mark.parametrize("reverse_scans", [False, True])
async def test_undo_shift_unique_values(bare_ds, tmp_path, shadow_rowid, reverse_scans):
    bare_ds.root_enabled = True
    db = bare_ds.add_memory_database(tmp_path.name, name="data")
    try:
        if shadow_rowid:
            # None of the aliases for the backup's hidden rowid are available.
            # The declared key also sorts differently from the write order.
            await db.execute_write_script("""
                create table items (rowid text primary key, _rowid_ integer unique,
                    oid text, __Undo_Order text);
                insert into items values ('b', 2, 'a', 'x'), ('c', 3, 'b', 'y'), ('a', 4, 'c', 'z');
            """)
            position = "_rowid_"
            extra = [{"column": c, "op": "upper"} for c in ("oid", "__Undo_Order")]
        else:
            await db.execute_write_script("""
                create table items (id integer primary key, pos integer unique);
                insert into items values (1, 2), (2, 3), (3, 4);
            """)
            position = "pos"
            extra = []

        async def rows():
            result = await db.execute(f"select * from items order by {position}")
            return [tuple(row) for row in result.rows]

        original = await rows()
        shift = {"column": position, "op": "math", "operator": "subtract", "value": 1}
        response = await bare_ds.client.post(
            UPDATE,
            actor=ROOT,
            json={"confirm_all_rows": True, "operations": [shift, *extra]},
        )
        assert response.status_code == 200, response.text
        assert [row[1] for row in await rows()] == [1, 2, 3]
        if reverse_scans:
            await db.execute_write("pragma reverse_unordered_selects = on")
        # Restoring 1 -> 2 before freeing 2 would violate the UNIQUE constraint.
        undo = await bare_ds.client.post(
            UPDATE + "/undo", actor=ROOT, json={"log_id": response.json()["log_id"]}
        )
        assert undo.status_code == 200, undo.text
        assert undo.json()["restored"] == 3
        assert await rows() == original
    finally:
        bare_ds.close()
