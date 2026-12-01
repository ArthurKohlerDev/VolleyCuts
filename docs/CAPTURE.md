# Local capture and circular buffer (Mission 05.2)

VolleyCuts can capture a confirmed live stream into a local, managed directory. Capture is off by default and requires an explicit consent flag. It can start manually from the local dashboard or automatically after the monitor confirms the configured channel is live. A live already present when the app starts is reconciled from current monitor state.

The Twitch path is `Streamlink -> FFmpeg -> MPEG-TS segments`; it uses the canonical channel login already held by the monitor and does not put OAuth credentials in process arguments. The development path uses FFmpeg `testsrc2` and a sine audio source through the same process supervisor, filesystem and segment-validation path. No Twitch access is needed for that path.

## Dependencies

The optional Python dependency is Streamlink 8.6.3. The Windows CI media tools are FFmpeg and FFprobe 9.1 from the [GyanD Windows release](https://github.com/GyanD/codexffmpeg/releases/tag/9.1). The installer pins `ffmpeg-9.1-essentials_build.zip` and verifies SHA-256 `b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd` before extracting only `ffmpeg.exe` and `ffprobe.exe` to a temporary folder. The repository contains no media-tool binaries. Missing optional tools do not prevent the app from starting.

Install the optional source dependency and provide FFmpeg/FFprobe on `PATH` for local capture:

```powershell
python -m pip install --no-deps --no-build-isolation -e '.[capture]'
python -m streamlink --version
ffmpeg -version
ffprobe -version
```

For the full CI media test locally, set `VOLLEYCUTS_TEST_FFMPEG_DIR` to a directory containing the two executable files.

Streamlink is BSD-2-Clause; see its [license](https://github.com/streamlink/streamlink/blob/8.6.3/LICENSE). FFmpeg licensing depends on the selected build and enabled codecs; consult the [FFmpeg legal page](https://ffmpeg.org/legal.html) and all bundled dependency licenses before redistribution. The `essentials` build used only in CI is not shipped by VolleyCuts.

## Process and storage boundaries

Subprocesses are created without a shell. Their stderr is drained and discarded, and raw command output is not logged. On Windows a Job Object with `KILL_ON_JOB_CLOSE` owns the Streamlink and FFmpeg processes; on POSIX the equivalent cleanup uses a new process group. The FFmpeg pipe is bounded by async backpressure.

Segments live under the configured capture directory, in `originals/<random-epoch>/segment-######.ts`. Names are application-generated. The managed directory and file handles reject reparse points and unsafe replacement. No growing CSV index is used: the runner advances one expected sequence at a time and considers a segment closed when the next file appears. On shutdown, the last segment is retained only if a following segment proved that FFmpeg closed it; an unconfirmed trailing file is discarded as potentially incomplete. A queue of three segments bounds pending validation. Each segment is probed for packet-level audio and video timestamps, codecs, dimensions, sample rate and channel count, then fully decoded before it enters the index. Packet boundaries avoid treating AAC stream-duration padding as real gaps. The stored duration is observed from media timestamps; individual segment lengths can vary around the two-second target.

The initial circular window is 180 seconds and 512 MiB, with a 1 GiB minimum free-space reserve. Configuration permits 15–1800 seconds and 8 MiB–8 GiB. The service keeps the newest validated segments and removes the oldest unreserved managed media until both configured limits hold. Removal is a two-phase operation: SQLite marks a row `DELETE_PENDING`, a checked Windows file handle removes only that generated segment from its recorded root and epoch, then SQLite deletes the row and increments lifetime removal metrics. On restart, pending removals are completed if the file still exists, and missing-file rows are reconciled. A physical deletion failure restores the row to `ACTIVE`.

SQLite migration 5 records the absolute storage root for each new segment. Changing the configured directory does not redirect old entries: retention and recovery continue to use the root stored with each row. Version-4 segments have no trustworthy root association and are retained as unresolved legacy entries; they are never interpreted as files in the current directory or deleted automatically. Recovery scans only known roots and the current root, removes exact generated segment names that have no matching record, and leaves other files alone. The database tracks epoch identity, sequence, and the latest audio/video timestamps, even after old segment rows are evicted.

Retained duration is the sum of observed segment durations. Continuous duration is calculated independently from the latest genuinely contiguous sequence, timestamp span, timeline group and codec; audio or video gaps, overlaps, timestamp regression, format changes and epoch changes split that window. Reconnection starts a new immutable epoch. A future internal consumer can reserve a window by epoch and time range through `CaptureService.reserve_window`; SQLite leases protect the physical segments from retention while the timeline lease protects in-process readers. At most eight leases, 180 seconds per lease and 360 seconds of active references are allowed. Leases expire after ten minutes and startup removes leases whose owning process is no longer running. The token is an internal value and is not exposed by the API.

When reservations temporarily block deletion, the service reports `BACKPRESSURE` and allows a transient byte margin of `max(4 MiB, min(32 MiB, 10% of the byte limit))` and a duration margin of `max(4 seconds, 10% of the duration limit)`. If a margin is exceeded, capture stops with `reservation_backpressure` rather than allowing unbounded growth. The same stop condition applies to insufficient free disk. Normally reaching 180 seconds does not stop capture; old unreserved segments rotate out. Bytes and duration report validated retained media. The separate validation-pending count and physical margin account for files being written or waiting in the bounded queue. SQLite metadata and database journals are not counted as media bytes.

The runner reads FFmpeg's monotonic `out_time_us` progress value. Repeated progress lines without a strictly increasing media timestamp do not reset the no-media watchdog; input pipe activity alone is not treated as successful media output. On Windows, each child is created suspended, assigned to the capture Job Object, and resumed only after assignment. FFprobe and decode helpers share that Job Object and are removed from the in-memory process list when they exit. The bounded validation worker fully decodes each two-second segment, which may become a CPU bottleneck on slower machines; the queue and physical margin expose backpressure rather than claiming unmeasured performance.

The dashboard and `/api/v1/capture/*` local API expose configuration, state, storage metrics and validated segment metadata. `GET /api/v1/capture/buffer` reports retained and continuous seconds, bytes, segment and reservation counts, pending validation, configured limits, discontinuities, free space, retention state and lifetime removals. `/api/v1/capture/status` exposes the same operational state. Neither endpoint returns OAuth tokens, absolute storage roots or source tool output. Host, origin and CSRF protections remain in effect. Synthetic capture is available internally to development/test code and is not exposed as a production endpoint.

## Scope and validation

Mission 05.2 adds a ten-minute endurance test through the real VolleyCuts service, SQLite, circular retention, managed file deletion, and the pinned local FFmpeg/FFprobe tools at 1280×720, 30 fps. It records elapsed time, produced/removed segments, peak physical media bytes, retained/continuous seconds, encoder CPU/working set, discontinuities, failure state and remaining child processes. These are observations from the machine that runs the test and are not performance claims for another notebook. Run it explicitly with `VOLLEYCUTS_TEST_FFMPEG_DIR` set to a folder containing `ffmpeg.exe` and `ffprobe.exe`; the regular Windows CI also runs it. The test uses only synthetic local media and never accesses Twitch. This mission does not export clips, perform visual recognition or analyze gameplay/audio signals. No real Twitch stream has been accessed or homologated.
