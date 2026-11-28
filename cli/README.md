# Staged Project Delivery CLI (Step 1)

The CLI requires Python 3.10 or newer and uses only the standard library. Run it from a target project directory by invoking the module from this directory:

```sh
cd path/to/staged-project-delivery/cli
cd /path/to/target-project
PYTHONPATH=/path/to/staged-project-delivery/cli python3 -m spd init < mapping.json
PYTHONPATH=/path/to/staged-project-delivery/cli python3 -m spd status
PYTHONPATH=/path/to/staged-project-delivery/cli python3 -m spd status --json
PYTHONPATH=/path/to/staged-project-delivery/cli python3 -m spd check
```

Alternatively, from `cli/`, set `PYTHONPATH=.` before invoking `python3 -m spd` while the target project's current directory is selected. `init` reads one structured mapping JSON document from stdin. It may receive empty stdin to create an explicitly unfrozen project with no checks.

Commands in this slice are `init`, `status [--json]`, and `check`. The state database, config, audit history, and evidence are stored under the target project's `.spd/`. Checks are argv arrays and run without a shell.

Run tests with:

```sh
cd cli
python3 -m unittest discover -s tests -v
```

Not implemented in Step 1: stage approval, report export, Agent adapter, gate enforcement, prior-stage smoke reruns, issue/rework or exception workflows, metrics collection, and delivery records. Displayed PASS evidence is not stage approval. `tool_version` is `0.3.0`, matching the repository VERSION.
