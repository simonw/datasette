import asyncio
import threading
from contextvars import ContextVar

import pytest

from datasette import hookimpl
from datasette.database import Database


@pytest.mark.parametrize("served", [False, True], ids=["headless", "served"])
async def test_database_events_are_delivered_in_order(bare_ds, tmp_path, served):
    ds = bare_ds
    ds.add_memory_database("existing", name="reports")
    path = tmp_path / "reports.db"
    path.touch()
    completed = asyncio.Event()
    observed = []
    request_context = ContextVar("request_context", default=None)

    class Listener:
        @hookimpl
        async def track_event(self, datasette, event):
            if datasette is not ds or event.name not in {
                "add-database",
                "remove-database",
            }:
                return
            if event.name == "add-database":
                await asyncio.sleep(0)
            observed.append(
                (event.name, event.actor, event.properties(), request_context.get())
            )
            if len(observed) == 2:
                completed.set()

    listener = Listener()
    ds.pm.register(listener)
    try:
        if served:
            assert (await ds.client.get("/")).status_code == 200
        else:
            await ds.start_background_tasks()

        def change_databases():
            db = Database(ds, path=path)
            assert ds.add_database(db, name="reports") is db
            assert ds.get_database("reports_2") is db
            assert ds.remove_database("reports_2") is None
            with pytest.raises(KeyError):
                ds.remove_database("reports_2")

        token = request_context.set("caller state")
        try:
            await asyncio.to_thread(change_databases)
        finally:
            request_context.reset(token)
        await asyncio.wait_for(completed.wait(), timeout=2)
        assert observed == [
            (
                name,
                None,
                {"database": "reports_2", "path": str(path), "is_mutable": True},
                None,
            )
            for name in ("add-database", "remove-database")
        ]
    finally:
        await ds.invoke_shutdown()
        ds.pm.unregister(listener)


@pytest.mark.parametrize("error_type", [RuntimeError, asyncio.CancelledError])
async def test_database_event_delivery_continues_after_listener_failure(
    bare_ds, monkeypatch, caplog, error_type
):
    ds = bare_ds
    received = []
    completed = asyncio.Event()

    async def track_event(event):
        received.append((event.name, event.path))
        if event.name == "add-database":
            raise error_type("listener failed")
        completed.set()

    monkeypatch.setattr(ds, "track_event", track_event)
    try:
        await ds.start_background_tasks()
        ds.add_memory_database("temporary", name="temporary")
        ds.remove_database("temporary")
        await asyncio.wait_for(completed.wait(), timeout=2)
        assert received == [("add-database", None), ("remove-database", None)]
        assert "listener failed" in caplog.text
    finally:
        await ds.invoke_shutdown()


async def test_overlapping_database_changes_are_delivered_in_registry_order(
    bare_ds, monkeypatch
):
    ds = bare_ds
    loop = asyncio.get_running_loop()
    add_registered = asyncio.Event()
    close_finished = asyncio.Event()
    resume_add = threading.Event()
    delivered = asyncio.Event()
    names = []
    db = Database(ds, memory_name="reports")
    queue_event = ds._queue_database_event
    close = db.close

    def pause_add(event_class, name, database):
        if event_class.name == "add-database":
            loop.call_soon_threadsafe(add_registered.set)
            assert resume_add.wait(2)
        queue_event(event_class, name, database)

    def signal_close():
        close()
        loop.call_soon_threadsafe(close_finished.set)

    async def track_event(event):
        names.append(event.name)
        if len(names) == 2:
            delivered.set()

    monkeypatch.setattr(ds, "_queue_database_event", pause_add)
    monkeypatch.setattr(db, "close", signal_close)
    monkeypatch.setattr(ds, "track_event", track_event)

    try:
        await ds.start_background_tasks()
        add = asyncio.create_task(asyncio.to_thread(ds.add_database, db, "reports"))
        try:
            await asyncio.wait_for(add_registered.wait(), timeout=2)
            remove = asyncio.create_task(
                asyncio.to_thread(ds.remove_database, "reports")
            )
            await asyncio.wait_for(close_finished.wait(), timeout=2)
            # Give removal an opportunity to submit its event while add is paused.
            await asyncio.wait({remove}, timeout=0.1)
        finally:
            resume_add.set()
            await add
        await remove
        await asyncio.wait_for(delivered.wait(), timeout=2)
        assert names == ["add-database", "remove-database"]
        assert "reports" not in ds.databases
    finally:
        await ds.invoke_shutdown()


async def test_shutdown_cancels_database_event_delivery(bare_ds, monkeypatch):
    ds = bare_ds
    started = asyncio.Event()
    cancelled = asyncio.Event()
    observed = []

    async def track_event(event):
        observed.append(event.name)
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    monkeypatch.setattr(ds, "track_event", track_event)
    try:
        await ds.start_background_tasks()
        ds.add_memory_database("temporary", name="temporary")
        ds.remove_database("temporary")
        await asyncio.wait_for(started.wait(), timeout=2)
        delivery = next(
            task
            for task in ds._background_tasks.tasks()
            if task.name == "database-events"
        )
        assert [event.name for event in ds._database_events] == ["remove-database"]
    finally:
        await ds.invoke_shutdown()
    assert cancelled.is_set()
    assert delivery.task.cancelled()
    assert not ds._database_events
    assert observed == ["add-database"]
