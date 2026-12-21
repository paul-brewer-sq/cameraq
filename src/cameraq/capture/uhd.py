"""Full-frame UHD viewing copies made only from the numbered original JPEGs."""
from pathlib import Path

from cameraq.errors import CameraQError
from cameraq.storage.library import UHD_FILENAME


def arguments(executable: str, count: int, output: Path) -> list[str]:
    return [
        executable, "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
        "-progress", "pipe:1", "-stats_period", "2", "-nostats",
        "-framerate", "30", "-start_number", "1", "-i", "frame_%06d.jpg",
        "-frames:v", str(count),
        "-vf", "scale=3840:2160:force_original_aspect_ratio=decrease:force_divisible_by=2:"
        "flags=lanczos,pad=3840:2160:(ow-iw)/2:(oh-ih)/2,setsar=1",
        "-c:v", "libx264", "-profile:v", "high", "-level:v", "5.1",
        "-preset", "medium", "-crf", "13", "-maxrate", "100M", "-bufsize", "200M",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", "-y", str(output),
    ]


def check_space(status: dict, count: int) -> None:
    # Budget for the VBV ceiling and buffer, mux overhead and the camera's storage reserve.
    needed = (count * 100_000_000 // (30 * 8) + 25_000_000) * 11 // 10
    if not status["supported"] or status["free_bytes"] < needed + status["warning_threshold_bytes"]:
        raise CameraQError("low_storage", "Insufficient free storage for 4K and the capture reserve.", 409)


def output_paths(images: Path) -> tuple[Path, Path]:
    final = images / UHD_FILENAME
    partial = images / ".viewing_4k.part"
    if final.is_symlink() or partial.is_symlink():
        raise CameraQError("unsafe_mission", "Unsafe 4K output path.", 409)
    return partial, final
