# CameraQ Media Library

The appliance Library lists standalone stills and time-lapse missions. The mission cards show capture duration, the count of surviving originals, preview playback duration, and total bytes in the mission directory. Expand **Details** for exposure, cadence, and video properties. Playback uses the selected preview. Downloads distinguish the preview and the verified 4K viewing copy. The player is loaded on demand.

The Library uses the actual capture timestamps and duration where available. Effective interval is estimated from the range of original JPEG modification times divided by the number of gaps between frames. Restored or edited file timestamps can make that estimate unreliable. Preview properties come from `ffprobe`. For historical missions, CameraQ prefers the standard preview and otherwise selects the most recently modified playable MP4 from the mission folder or its images directory. Unknown values are shown as unavailable.

Storage is the sum of regular-file sizes. Mission storage includes originals, generated MP4s, logs, telemetry, and metadata. Available storage comes from the filesystem. The per-mission catalog is cached in memory and invalidated by updates to mission metadata or directory timestamps, with a five-minute fallback for external file changes. Representative JPEGs use a bounded in-memory cache. Source files stay in their existing directories. The browser refreshes counts while the Library is open and keeps playback and open details in place.

## Full-frame 4K viewing copies

Completed time-lapses with saved frames, including early stops, queue a second product after preview processing. Failed partial captures remain preview-only. Historical missions are opt-in via **Generate 4K**. A valid existing UHD file in the mission or images directory is recognized independently of the preview. **Download 4K** serves the verified product as an attachment with HTTP range support.

Both encodes share one worker and capture priority. Scheduling a capture or starting capture suspends the encoder. The Library shows queued or suspended work and actual FFmpeg frame progress. After an interruption, queued and processing UHD jobs restart from the originals. If a job fails, check storage, FFmpeg availability and the complete numbered sequence before choosing **Retry 4K**. The existing preview remains usable. Deletion is blocked until processing ends.

The worker reads every numbered JPEG in order at 30 fps. It scales proportionally with Lanczos and centers the entire frame on a black 3840 × 2160 canvas. A 4:3 original has side bars. No cropping, stacking or interpolation between frames is applied. The Pi uses x264 High Level 5.1, CRF 13, a 100 Mb/s maximum rate, 200 Mb buffer, yuv420p and fast start. The medium preset limits appliance CPU time relative to the earlier external slow encode. The disk check reserves the configured low-space threshold plus an allowance based on the maximum rate. FFprobe checks format, dimensions, frame rate, frame count and duration before an atomic rename to `images/viewing_4k.mp4`.

- Request generation with `POST /api/library/missions/<id>/4k` and the same-origin header `X-CameraQ-Action: generate-4k`. Duplicate requests share the existing job.
- Read `uhd_state`, `uhd_frames`, `uhd_paused`, `uhd_error` and `uhd` in `GET /api/library`.
- Download with `GET /api/library/missions/<id>/4k/download`.

## Deleting missions

Choose **Delete Mission** and review the date, identifier, capture duration, original count, and storage. Confirming purges the full time-lapse directory. Still deletion has its own existing workflow.

Active, scheduled, encoding, and unknown-state missions are held. Mission `2026-12-02_212850_timelapse` has a dedicated UI and server hold. Release that hold through a reviewed change only after independent archive verification and explicit operator release.

The server detaches the validated mission directory under the storage lock and purges the detached directory. A failed purge reports the retained hidden `.deleting-…` directory so an operator can inspect what remains. The reported mission bytes are logical file sizes, so the increase in free disk space can differ. Review deletion failures before any manual cleanup.

## Deployment and rollback

Use the appliance checkout on `feature/bootstrap-v0.1`. Before updating it, coordinate archive transfers, confirm the capture and encoder are idle, and record the running commit in a local checkpoint branch. Record the runtime configuration checksum and mission inventory. Fast-forward to the reviewed release commit, then restart only `cameraq.service`. Verify `/api/status`, `/api/library`, and the Library in a browser.

To roll back, wait for capture and encoding to become idle. From the appliance checkout, switch to the local checkpoint branch and restart `cameraq.service`. A normal Git switch preserves compatible local changes and stops if they conflict. Keep runtime configuration, local files, and mission storage in place. Verify camera status, preview playback, and the mission inventory after rollback. The Git checkpoint covers application code. It cannot restore media already permanently deleted through the Library.
