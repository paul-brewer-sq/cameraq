# CameraQ Media Library

The appliance Library lists standalone stills and time-lapse missions. The mission cards show capture duration, the count of surviving originals, preview playback duration, and total bytes in the mission directory. Expand **Details** for exposure, cadence, and video properties. Playback uses the selected preview. Downloads distinguish the preview and the verified 4K viewing copy. The player is loaded on demand.

The Library uses the actual capture timestamps and duration where available. Effective interval is estimated from the range of original JPEG modification times divided by the number of gaps between frames. Restored or edited file timestamps can make that estimate unreliable. Preview properties come from `ffprobe`. For historical missions, CameraQ prefers the standard preview and otherwise selects the most recently modified playable MP4 from the mission folder or its images directory. Unknown values are shown as unavailable.

Storage is the sum of regular-file sizes. Mission storage includes originals, generated MP4s, logs, telemetry, and metadata. Available storage comes from the filesystem. The per-mission catalog is cached in memory and invalidated by updates to mission metadata or directory timestamps, with a five-minute fallback for external file changes. Representative JPEGs use a bounded in-memory cache. Source files stay in their existing directories. The browser refreshes counts while the Library is open and keeps playback and open details in place.

## Preview generation and legacy 4K downloads

CameraQ creates one 1920 × 1080 H.264 review MP4 from the numbered JPEGs at
30 fps. The preview keeps the full frame, with padding as needed. Capture takes
priority over the preview worker, and interrupted 1080p work resumes on startup.
When the preview finishes, Control shows **Idle** and retains the last mission
result. The Pi has no second encoding stage.

Use CameraQ Studio on Mac-mini2 for high-resolution production from the original
JPEG sequence. Keep the originals for that workflow.

**Download 4K** appears only for a verified existing 3840 × 2160 H.264 viewing
copy. CameraQ checks the frame count, frame rate and duration independently of the
1080p preview. It leaves archived metadata, including obsolete job fields, intact.
Those fields no longer schedule work or block a completed mission. An incomplete
file is neither served nor regenerated.

## Deleting missions

Choose **Delete Mission** and review the date, identifier, capture duration, original count, and storage. Confirming purges the full time-lapse directory. Still deletion has its own existing workflow.

Active, scheduled, encoding, and unknown-state missions are held. Mission `2026-12-02_212850_timelapse` has a dedicated UI and server hold. Release that hold through a reviewed change only after independent archive verification and explicit operator release.

The server detaches the validated mission directory under the storage lock and purges the detached directory. A failed purge reports the retained hidden `.deleting-…` directory so an operator can inspect what remains. The reported mission bytes are logical file sizes, so the increase in free disk space can differ. Review deletion failures before any manual cleanup.

## Deployment and rollback

Use the appliance checkout on `feature/bootstrap-v0.1`. Before updating it, coordinate archive transfers, confirm the capture and encoder are idle, and record the running commit in a local checkpoint branch. Record the runtime configuration checksum and mission inventory. Fast-forward to the reviewed release commit, then restart only `cameraq.service`. Verify `/api/status`, `/api/library`, and the Library in a browser.

To roll back, wait for capture and encoding to become idle. From the appliance checkout, switch to the local checkpoint branch and restart `cameraq.service`. A normal Git switch preserves compatible local changes and stops if they conflict. Keep runtime configuration, local files, and mission storage in place. Verify camera status, preview playback, and the mission inventory after rollback. Rolling back to an older encoder release may re-enable automatic 4K jobs, including legacy jobs marked as unfinished. The Git checkpoint covers application code. It cannot restore media already permanently deleted through the Library.
