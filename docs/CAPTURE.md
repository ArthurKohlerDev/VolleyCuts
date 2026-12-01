# Local capture (Mission 05.1)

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

Segments live under the configured capture directory, in `originals/<random-epoch>/segment-######.ts`. Names are application-generated. The managed directory and file handles reject reparse points and unsafe replacement. FFmpeg's CSV segment index is private temporary data and is removed when the pipeline stops. A segment is indexed only after FFmpeg closes it, then FFprobe inspection and full FFmpeg decoding succeed. The stored duration is observed from media timestamps; individual segment lengths can vary around the two-second target.

The default provisional bounds are 180 seconds, 512 MiB total, and 1 GiB of minimum free disk space. Configuration permits 15–1800 seconds and 8 MiB–8 GiB. The byte and observed-duration bounds include all previously retained segments. At a bound the capture stops safely; this mission does not yet implement the retention and reservation management planned for Mission 05.2, so operators should use a fresh capture directory for another bounded run rather than remove files behind the database's back.

The dashboard and `/api/v1/capture/*` local API expose configuration, state, storage metrics and validated segment metadata. They never return OAuth tokens, local storage paths or source tool output. Synthetic capture is available internally to development/test code and is not exposed as a production endpoint.

## Scope and validation

Mission 05.1 provides a real local FFmpeg source and managed process lifecycle. It does not export clips, perform retention, visual recognition, audio analysis, or access Twitch during tests. A synthetic test validates the actual VolleyCuts capture service and SQLite metadata; it is distinct from earlier standalone FFmpeg performance experiments. No real Twitch stream has been accessed or homologated.
