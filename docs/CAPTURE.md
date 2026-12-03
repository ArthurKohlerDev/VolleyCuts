# Local capture, circular buffer and clip extraction (Mission 05.3)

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

SQLite migration 5 records the absolute storage root for each new segment. Changing the configured directory does not redirect old entries: retention and recovery continue to use the root stored with each row. Version-4 segments have no trustworthy root association and are retained as unresolved legacy entries; they are never interpreted as files in the current directory or deleted automatically. Recovery scans only known roots and the current root, removes exact generated segment names that have no matching record, and leaves other files alone. The database tracks epoch identity, sequence, and the latest audio/video timestamps, even after old segment rows are evicted. Migration 6 adds an owner-instance ID and process creation token to new reservations while preserving older leases with unknown identities.

Retained duration is the sum of observed segment durations. Continuous duration is calculated independently from the latest genuinely contiguous sequence, timestamp span, timeline group and codec; audio or video gaps, overlaps, timestamp regression, format changes and epoch changes split that window. Reconnection starts a new immutable epoch. A future internal consumer can reserve a window by epoch and time range through `CaptureService.reserve_window`; SQLite leases protect the physical segments from retention while the timeline lease protects in-process readers. At most eight leases, 180 seconds per lease and 360 seconds of active references are allowed. Leases expire after ten minutes. On Windows, recovery inspects process handles using query/synchronize rights, a zero-time wait and process creation time; it never sends a signal. A mismatched creation time detects PID reuse. Indeterminate process state and legacy leases without an identity are preserved until expiry. The token is an internal value and is not exposed by the API.

When reservations temporarily block deletion, the service reports `BACKPRESSURE` and allows a transient byte margin of `max(4 MiB, min(32 MiB, 10% of the byte limit))` and a duration margin of `max(4 seconds, 10% of the duration limit)`. If a margin is exceeded, capture stops with `reservation_backpressure` rather than allowing unbounded growth. The same stop condition applies to insufficient free disk. Normally reaching 180 seconds does not stop capture; old unreserved segments rotate out. Bytes and duration report validated retained media. The separate validation-pending count and physical margin account for files being written or waiting in the bounded queue. SQLite metadata and database journals are not counted as media bytes.

The runner reads FFmpeg's monotonic `out_time_us` progress value. Repeated progress lines without a strictly increasing media timestamp do not reset the no-media watchdog; input pipe activity alone is not treated as successful media output. On Windows, each child is created suspended, assigned to the capture Job Object, and resumed only after assignment. FFprobe and decode helpers share that Job Object and are removed from the in-memory process list when they exit. The bounded validation worker fully decodes each two-second segment, which may become a CPU bottleneck on slower machines; the queue and physical margin expose backpressure rather than claiming unmeasured performance.

The dashboard and `/api/v1/capture/*` local API expose configuration, state, storage metrics and validated segment metadata. `GET /api/v1/capture/buffer` reports retained and continuous seconds, bytes, segment and reservation counts, pending validation, configured limits, discontinuities, free space, retention state and lifetime removals. `/api/v1/capture/status` exposes the same operational state. Neither endpoint returns OAuth tokens, absolute storage roots or source tool output. Host, origin and CSRF protections remain in effect. Synthetic capture is available internally to development/test code and is not exposed as a production endpoint.

## Local clip extraction (Mission 05.3)

An internal request can select the last 5–60 seconds or a bounded event window from one continuous timeline group. SQLite reserves the selected segments against circular retention while a persistent local render queue processes the request. The queue admits at most five active jobs; completed local clips and clips awaiting human review no longer consume a render slot. An idempotency key prevents a repeated request from creating a second local job. Local clips are inserted into the existing `clips` library with origin `LOCAL_CAPTURE`, where the existing approval and media playback/download controls apply. They are not posted to Twitch.

The renderer concatenates the reserved transport-stream segments, trims to the requested interval, encodes H.264/AAC MP4, probes metadata, checks MP4 structure, and fully decodes the result before publishing it atomically. Input segments remain protected by the lease throughout rendering and validation. The lease is released before publishing READY in SQLite, so a ready clip no longer pins the circular buffer. Arriving post-event segments are attached to waiting local jobs in the same SQLite transaction that indexes each segment, before retention can claim it. Job insertion also catches up segments indexed since the initial lease. This protects a queued event while another render is active; exceeding the total reservation budget fails that waiting job explicitly. Output is stored under the managed clips directory rather than the circular buffer; its size is bounded. FFmpeg and FFprobe stderr and command output are discarded and not exposed to the local API.

`POST /api/v1/capture/clips` creates a last-seconds job or an event-window job. `GET /api/v1/capture/jobs` and `GET /api/v1/capture/jobs/{id}` expose sanitized job state; `POST /api/v1/capture/jobs/{id}/cancel` cancels a queued or active render. Job responses do not include reservation tokens or filesystem paths. The unified library at `/api/v1/clips` shows completed local and official clips, and its existing media endpoint serves a ready local MP4.

On startup, interrupted rendering is marked failed and is not replayed. A job that had completed probe, structural, and full-decode validation records the metadata before atomically publishing the output. If the process exits between publication and marking the database row ready, startup adopts the file only when the managed file handle opens, its exact size matches the persisted metadata, and its MP4 box structure validates. A missing, mismatched, or malformed file is failed and any safely managed incomplete output is removed. Temporary `.part` files are cleaned by exact generated name only when their ID belongs to a local render job; official download temporaries remain under their own manager. This recovery avoids silently creating a second file or treating an incomplete render as ready.

## Scope and validation

Mission 05.2 adds a ten-minute endurance test through the real VolleyCuts service, SQLite, circular retention, managed file deletion, and the pinned local FFmpeg/FFprobe tools at 1280×720, 30 fps. It records elapsed time, produced/removed segments, peak physical media bytes, retained/continuous seconds, encoder CPU/working set, discontinuities, failure state and remaining child processes. These are observations from the machine that runs the test and are not performance claims for another notebook. Run it explicitly with `VOLLEYCUTS_TEST_FFMPEG_DIR` set to a folder containing `ffmpeg.exe` and `ffprobe.exe`; the regular Windows CI also runs it. The test uses only synthetic local media and never accesses Twitch. Mission 05.3 also tests two 30-second local cuts, including a 25-second pre-event and 5-second post-event window, with synchronized synthetic color/audio markers, metadata checks, full decoding, library review and continued capture. Visual recognition and gameplay/audio analysis remain outside this mission. No real Twitch stream has been accessed or homologated.


## Continuing from another computer

The local checkout used for Mission 05.3 has a read-only `.git` directory: its HEAD is still `58c9b853f11dc3ac9e6285b9fdf6a1eff855c20b` while the working files and published branch contain later changes. Do not reset or clean this checkout to reconcile it. The complete reviewed source is published on `mission/05-capture-buffer` in PR #5; use a fresh clone on the personal computer, fetch that branch, and verify the published commit recorded in the PR/report before continuing. Run `scripts/setup.ps1`, provide the optional media tools, and execute the test commands from README. Do not copy the local virtual environment, databases, logs, credentials, media or the untracked design directory. Human validation and integration remain pending.


### Recorded synthetic observations (2026-12-01)

The local Windows fixture used 640×360 at 30 fps and a synchronized color/audio transition. Both the last-seconds request and the 25-second pre-event plus 5-second post-event request produced 30.000-second MP4s. Color and audio levels were checked on each side of the expected marker with a 0.3-second tolerance; this bounds the fixture check and is not a frame-accuracy guarantee. Probe metadata, complete decode, HTTP playback/range/download, approval/rejection, ongoing capture and lease release passed.

The event job took 5.57 seconds from request to ready, including the wait for posterior media; its stored render/validation processing time was 0.859 seconds. The two MP4s occupied 16,853,699 bytes; capture plus those outputs occupied 27,721,227 managed media bytes at observation. Sampling the render helpers at 50 ms observed 4.391 CPU seconds and a largest individual process peak working set of 153,878,528 bytes. Sampling can miss short-lived helpers; these numbers are neither aggregate application resource totals nor performance predictions for another notebook. Tests assert the renderer and capture child processes have exited at shutdown. Only synthetic media was used.


## C.01 — fronteiras temporais de reservas (em revisão)

Quando o início solicitado cai entre dois segmentos consecutivos, a reserva inclui o segmento anterior ativo dentro da mesma época e valida a fronteira com as regras existentes de sequência, grupo, identidade, codecs, áudio e integridade. A seleção e a reserva em memória seguem a mesma regra. Não há tolerância nova nas bordas externas: mídia já removida ou ainda não capturada continua indisponível. A transação SQLite protege ambos os segmentos contra retenção concorrente. A política de continuidade existente admite diferenças de até 0,1 s; esta correção não altera esse limite nem prova que todas as diferenças aceitas correspondem a mídia contínua. A renderização concatena a mídia selecionada e utiliza o offset solicitado; pequenas diferenças entre PTS e duração real de quadros continuam sujeitas à resolução da mídia.

Falhas de borda indisponível e descontinuidade geram mensagens fixas sanitizadas, sem caminhos, identificadores ou timestamps. Homologação com mídia autorizada permanece pendente.

## Automação 09.1 — janela live por evento (experimental)

O consumidor automático usa `VisualEvent.pts` como instante do evento e encaminha o mesmo
PTS, a identidade broadcaster/stream, a época e o `timeline_group` a
`LocalClipService.request_event`. UTC é usado apenas para percorrer o diário SQLite; não
há conversão de horário da transmissão para PTS. Grupos não combinam identidades
diferentes e têm limite de 10 s entre eventos. O serviço espera 10 s sem novo evento antes
de pontuar o grupo, permitindo agrupar a sequência sem perder o trecho posterior.

A janela inicial é de 25 s antes e 5 s depois do último evento (30 s no total). O renderer
existente reserva mídia, anexa segmentos que chegam depois, verifica continuidade e
retenção, codifica H.264/AAC e valida probe, estrutura e decodificação antes de marcar o
clipe para revisão. Esta branch reaplica exclusivamente o commit C.01
`62aa6ea399c7060e617f61a8ddef0c4d9c225c80` como
`26034604ea0e1d1fde4fda747d693336bf91f12d` sobre a base 08.1, porque a seleção/reserva
existente precisa incluir o segmento predecessor numa fronteira interna aceita. PR #8
permanece separado e sem alterações.

O progresso do consumidor fica em tabelas próprias da migração SQLite 9; evento, candidato
e render request têm chaves idempotentes. A fila do score admite até 25 candidatos ativos
e adia uma repetição após `queue_full` com backoff persistido (1, 2, 4, 8, 16 e até 30 s).
O limite existente de jobs e reservas do renderer continua sendo a autoridade para carga,
espaço, retenção, lacunas e fim da transmissão. Falhas ficam no candidato como categorias
sanitizadas. Desativar cancela grupos e candidatos ainda não submetidos; jobs locais já
submetidos continuam a ser reconciliados e nunca são publicados na Twitch.

Candidatos que se sobrepõem a uma janela selecionada no mesmo broadcaster, stream, época
e grupo temporal são marcados `REJECTED` com `duplicate_window`; janelas em outro contexto
continuam separadas. Como não há previsão de eventos futuros, vence a primeira janela
aceita, mesmo se um evento posterior pudesse receber score maior.

Para ligar, o usuário primeiro habilita a captura e confirma consentimento, escolhe buffer
de pelo menos 60 s, inicia um perfil OCR calibrado com ambos os lados do placar e só então
envia `PUT /api/v1/score-automation/config` em loopback com `enabled=true`. Um limiar
abaixo de 60 também exige `experimental=true`; 40 é o mínimo suportado. `GET
/api/v1/score-automation/status` e `/candidates` mostram estado, nota, classificação,
sinais e resultado de renderização. Para interromper novas seleções, enviar `enabled=false`.
Na 09.1, o Just Volleyball real não foi calibrado ou homologado; o fluxo só foi exercitado
com a fonte sintética. Não ativar na transmissão real até a homologação humana do detector.
