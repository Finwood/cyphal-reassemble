# canedge-cyphal logging — design

**Status:** Approved (2026-11-29)
**Package:** `canedge-cyphal`
**Issue:** https://github.com/Finwood/cyphal-reassemble/issues/13

`canedge-cyphal convert` and `canedge-cyphal reassemble` are quiet while they work. A run should show when a stage starts, one line per hive session after that session finishes, and when the stage ends. Failures, marker writes, and stuck files stay visible even when the summary lines are hidden.

## Goals

- Python `logging` throughout `canedge_cyphal`, with the session and stage lines emitted by the library.
- The CLI owns the handler and the verbosity flags.
- A terminal gets a Rich handler. Any other stderr gets a plain stream handler.
- A failure is an error for that file, with a traceback. Writing an error marker is a warning. File handling is debug.
- Warnings and errors name the session, the paths, and the error text, so they stand alone at quiet verbosity.

## Non-goals

- No logging changes in `cyphal-reassemble`, including the C++ `frames_in` / `transfers_out` / `errors` / `oom` stderr line.
- No progress bar, and no log line per CAN frame or transfer row.
- No "again" line for convert. A newer MF4 is the debug read of that file.
- Usage errors stay plain stderr and exit 2. They are not log records.

## Approaches

| Approach | Trade-off | Outcome |
| --- | --- | --- |
| Log the session line in the library. The CLI only installs the handler and sets the level. | `convert_tree` and `publish_session` keep their return values. Any caller that configures logging sees the same lines. | Chosen |
| Return session results and let the CLI log the line. | The sentence lives in one place, and `convert_tree` must grow a result list. A non-CLI caller sees no progress. | Rejected |
| Pass a progress callback into the library. | Tests can collect events without logging. The issue asks for standard logging, not a callback. | Rejected |

## Handler and flags

Logs go to stderr. The CLI configures `logging.getLogger("canedge_cyphal")` in `main`. Modules use `logging.getLogger(__name__)`. Importing the package does not install a handler. When the CLI installs its handler it sets `propagate` to false so a record is not printed twice.

A run is interactive when `sys.stderr.isatty()` is true. Interactive runs use `rich.logging.RichHandler`. Every other run uses `logging.StreamHandler` with `%(asctime)s %(levelname)s %(message)s`. Both handlers format the time as `%Y-%m-%d %H:%M:%S`. The logger name is not in the format. The level is the handler's field, not a second copy inside the message.

```text
2026-11-29 21:02:01 INFO AABBCCDD/00000002 3 files (12.4 MiB)
```

Add `rich>=13` to `canedge-cyphal`.

`TRACE` is level 5 and `NOTICE` is level 25, registered with `logging.addLevelName`, so the stream handler and Rich both print those names. `-v` and `-q` count. The level is `verbose_count - quiet_count`, clamped to this map: `0` INFO, `1` DEBUG, `2` TRACE, `-1` NOTICE, `-2` WARNING. Extra flags stay at the near end. One of each cancels to INFO. `-q` shows the NOTICE stage lines and hides the INFO session lines. `-qq` leaves warnings and errors.

## What a run shows

A session is `AABBCCDD/00000002`: the logger id as stored, a slash, and the session number in 8 digits. Size is the parquet bytes written, shown in MiB (`1024 * 1024`, one decimal). Duration is the time from the start line to the end line, `mm:ss` under an hour and `h:mm:ss` at an hour or more. Minutes and seconds are zero-padded. Counts use a singular noun for one item.

The start count is the work about to run. For convert, that is due `.MF4` and `.MFC` files, and the line still says "MF4 files". For reassemble, that is due sessions. The end count is successes. Append `, N failed` only when N is not zero. A stage with nothing to do logs one NOTICE line, `no files to convert` or `no sessions to reassemble`, and does not also log the zero start and end pair. Start and end lines are NOTICE. The per-session line is INFO.

```text
converting 5 MF4 files...
AABBCCDD/00000002 3 files (12.4 MiB)
EEFF0011/00000003 2 files (0.8 MiB)
5 files (13.2 MiB) converted in 01:07

reassembling 2 sessions...
AABBCCDD/00000002 CAN1 1200, CAN2 40 (1.2 MiB)
EEFF0011/00000003 CAN1 10 (0.4 MiB)
2 sessions (1.6 MiB) reassembled in 00:42
```

Convert keeps the thread pool. The session line is logged when that session's files have finished, even if another session is still running. `files` is how many parquets were written. Channel names on a reassemble line are the `channel` values stored on the transfers (the bus name when a channel map renames one, otherwise `CAN1`, `CAN2`, and so on), sorted by name, as `NAME count` joined by `, `. A successful session with no transfers omits the channel list: `AABBCCDD/00000002 (0.0 MiB)`.

A convert session that had file failures still logs one summary, without the exception text: `AABBCCDD/00000002 2 files (4.0 MiB), 1 failed`. A reassemble session that raises logs `AABBCCDD/00000002 failed` and adds nothing to the end size. The end line then reads `2 files (4.0 MiB) converted in 00:18, 1 failed` or `0 sessions (0.0 MiB) reassembled in 00:04, 1 failed`.

## Failures, markers, and a session run again

Every caught failure is logged at ERROR with `exc_info`, then the existing marker is written. The error message names the stage, the session, the source, the destination, and the exception text. Convert names that MF4 or MFC and the parquet it was writing. Reassemble names the frame directory and the transfer parquet being written. One reassemble failure is one error, not one error per frame parquet.

`write_error_marker` itself logs a WARNING. The warning names the session, the stage, the marker path, the subject, and the first line of the exception text. It does not include a traceback. Callers pass the session label in. The marker file body is unchanged.

On the stream handler that looks like this. The message is the text after the level.

```text
2026-11-29 21:02:01 ERROR convert AABBCCDD/00000002 00000001-66019E14.MF4 -> frames/logger=AABBCCDD/session=00000002/00000001-66019E14.parquet failed: CRC mismatch
Traceback (most recent call last):
  ...
RuntimeError: CRC mismatch
2026-11-29 21:02:01 WARNING wrote error marker AABBCCDD/00000002 stage=mf4 path=/data/mf4/AABBCCDD/00000002/00000001-66019E14.MF4.error for 00000001-66019E14.MF4: CRC mismatch
```

A reassemble failure uses the same two records. The error names the frame directory and the temporary transfer parquet. The warning uses `stage=reassemble` and the `reassemble.error` path.

A later run that leaves a file or session alone because its error marker is newer logs that skip at TRACE. The marker is still there, so the same line would fire on every later run. It does not count that work in the start line:

```text
2026-11-29 21:02:01 TRACE convert skip AABBCCDD/00000002 00000001-66019E14.MF4: error marker is newer (00000001-66019E14.MF4.error)
2026-11-29 21:02:01 TRACE reassemble skip AABBCCDD/00000002: reassemble.error is newer than the frame parquets
```

Leaving a file or session alone because the output is already newer is TRACE. Deleting a marker after a successful retry is debug.

A session that already has a transfer parquet, and is reassembled because a frame parquet is newer, logs one INFO line before that work. It names the newest frame file and the transfer file it superseded:

```text
2026-11-29 21:02:01 INFO reassemble AABBCCDD/00000002 again: frame 00000003-66019E16.parquet is newer than A1B2C3D4.parquet
```

A first reassembly, with no transfer parquet yet, has no "again" line. `--force` logs debug `reassemble AABBCCDD/00000002 because --force` and does not also log "again".

The CLI stops printing `nothing to do` and stops printing a caught session exception. Exit codes stay 0, 1 when any file or session failed, and 2 for usage errors (`--workers 0`, a bad channel map).

## Debug

Each of these is one DEBUG record, with the session id and the paths or counts needed to understand it. Records from the convert pool include that context because lines interleave.

- The `canedge-mf4` binary path that was chosen.
- An older upload dropped for a newer one.
- An MF4 or MFC read, with its row count, and the parquet written, with its size.
- An error marker or a stale parquet removed.
- A partial `.parquet.tmp` removed.
- Each frame parquet taken into a reassembly.
- The channel-map assignment applied to a channel, and the DuckDB memory limit used for a session.
- The transfer parquet written, with its per-channel counts and size, and each previous transfer parquet removed.

## Left to the builder

- The argparse shape that accepts `-v` and `-q` on either side of the subcommand.
- How `session_is_due` exposes "first run", "frames newer", "transfers current", "marker newer", and "forced", as long as the log lines above are the ones the user sees.
- Wording of a debug line may vary. The event, the level, and the session and paths may not.

## Tests

Pytest stderr is not a terminal, so the suite sees the stream handler. Assert the message text, not Rich markup.

- A convert of two sessions logs two session lines, the start line, and the end line, and logs a session line when that session finishes.
- An up-to-date file produces a TRACE skip and no session line. A marker-blocked file produces a TRACE skip and is absent from the start count. An empty stage logs one idle NOTICE line and not the zero start and end pair.
- A failed convert file produces an ERROR whose record has exception info, then the marker warning, and the session summary does not contain the exception text.
- A reassemble of a session with a newer frame logs the "again" line and then the channel counts. `--force` logs the debug reason and not the "again" line.
- `-q` shows NOTICE and hides INFO, DEBUG, and TRACE. `-qq` leaves warnings and errors. `-v` shows a per-file debug line. `-vv` shows a TRACE skip. `-v -q` is INFO.
- The existing exit-2 tests still find their plain stderr text for a bad channel map and `--workers 0`.
