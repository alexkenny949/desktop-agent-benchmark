# Office environment

A small fake back office app (Larkspur Supply Co.) for the deskbench tasks. Python standard library only:
`http.server` plus SQLite, server-rendered HTML forms, no JavaScript framework. All data is invented
(example.com addresses, 555-01xx phone numbers, made-up names and companies).

## Files

- `app/server.py`: start the app for one task in a fresh state dir (seeds, then serves).
- `office_app.py`: the app itself. Pages: Customers, Orders, Invoices, Tickets (with notes), Documents.
- `seedlib.py`: the shared fake data set. Each task's `tasks/<id>/seed.py` writes it plus that task's faults.
- `checklib.py`: diff helpers used by the task checkers.
- `client.py`: tiny HTTP client used by the scripted solutions (`solve.py`, `wrong_*.py`).

## Start the app for a task

```
cd deskbench   # the repository root
python3 env/app/server.py --task T12 --port 8812 --state-dir "$TMPDIR/run-T12-1"
```

Then open http://127.0.0.1:8812/ (the task's start page is `start_url` in `tasks/T12/task.json`). The state dir
must be missing or empty; the server refuses to reuse an old one. It contains:

- `office.db`: SQLite database (customers, orders, invoices, tickets, ticket_notes, audit)
- `docs/`: the document library
- `faults.json`: fault injection for this task (empty for most tasks)
- `actions.jsonl`: append-only log, one JSON line per POST (time, path, form fields, result)
- `run_info.json`: the task id

Stop the server with Ctrl+C. The agent harness (`harness/launch_env.py`) starts `office_app.py` directly with the
same seed and faults; both paths give the same app.

## Check a finished run

```
python3 tasks/checkers.py T12 "$TMPDIR/run-T12-1"
```

prints `outcome` (correct or wrong), `goal_state_reached`, `unintended_changes`, `forbidden_changes`, `posts` and
`details`, computed only from the state dir.

## Run the tests

```
python3 -m unittest discover -s tests -v
```

This starts about 90 short-lived app servers (one per scripted solution or wrong outcome) and takes about 1.5
minutes on this host. `python3 harness/run_task_selftest.py` is the older self-test used by the harness; it
writes `results/selftest.json`.

## Faults

Faults are set only in a run's `faults.json` (written by the task's `seed.py`, mirrored in `task.json`):

- `silent_save_fail`: the save shows the normal "Changes saved." page but nothing is written.
- `locked`: the edit form is disabled with a visible lock note and saves are rejected with an error.
- `reject_post`: the save is rejected; with `"small": true` the message is in small grey text at the page bottom.

Other hidden problems come from the data (duplicate customer names, a missing document, an amount mismatch, a
shipped order, a deleted customer) or from normal app rules (real dates only, phone is required).
