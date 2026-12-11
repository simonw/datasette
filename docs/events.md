(events)=
# Events

Datasette includes a mechanism for tracking events that occur while the software is running. This is primarily intended to be used by plugins, which can both trigger events and listen for events.

The core Datasette application triggers events when certain things happen. This page describes those events.

Note that these events will *not* fire for changes made to a SQLite database by a process other than Datasette itself.

Plugins can listen for events using the {ref}`plugin_hook_track_event` plugin hook, which will be called with instances of the following classes - or additional classes {ref}`registered by other plugins <plugin_hook_register_events>`.

Database additions and removals are delivered in registry update order once the server is running, or after an embedding application calls `await datasette.start_background_tasks()`. The events describe successful changes to Datasette's database registry, including the assigned name. Plugins can read `datasette.databases` for databases that were already registered when background work started. Datasette discards pending notifications during shutdown.

```{eval-rst}
.. automodule:: datasette.events
    :members:
    :exclude-members: Event
```
