from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import tempfile
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# Discord's default upload threshold (safety margin set to 24.5 MB)
MAX_DISCORD_FILE_BYTES: int = int(24.5 * 1024 * 1024)


class MediaCompressor:
    """Asynchronous utility to compress video and audio files using FFmpeg/FFprobe to satisfy Discord size limits."""

    @staticmethod
    async def get_duration(file_path: Path) -> Optional[float]:
        """Extract media duration in seconds using ffprobe."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(file_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode == 0 and stdout:
                duration_str = stdout.decode().strip()
                val = float(duration_str)
                if val > 0:
                    return val
        except Exception as exc:
            logger.warning("ffprobe duration probe failed for %s: %s", file_path, exc)
        return None

    @classmethod
    async def compress_media(
        cls,
        file_bytes: bytes,
        filename: str,
        target_max_bytes: int = MAX_DISCORD_FILE_BYTES,
        progress_reporter: Optional[Any] = None,
    ) -> Tuple[bytes, bool, str]:
        """Compress video or audio bytes if they exceed target_max_bytes.

        Returns:
            Tuple[bytes, bool, str]: (result_bytes, was_compressed, detail_message)
        """
        orig_size = len(file_bytes)
        orig_mb = orig_size / (1024 * 1024)

        if orig_size <= target_max_bytes:
            return file_bytes, False, f"Size {orig_mb:.2f} MB is within limit."

        ext = Path(filename).suffix.lower()
        is_video = ext in (".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv")

        logger.info(
            "Media '%s' (%s, %.2f MB) exceeds Discord limit (%.2f MB). Starting FFmpeg compression...",
            filename, "video" if is_video else "audio", orig_mb, target_max_bytes / (1024 * 1024),
        )

        if progress_reporter:
            try:
                await progress_reporter.update(
                    f"⚙️ **[FFmpeg Compression]** 檔案大小 ({orig_mb:.1f} MB) 超過 Discord 上限 (25 MB)，正在自動壓縮中...",
                    force=True,
                )
            except Exception:
                pass

        with tempfile.TemporaryDirectory() as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            in_file = tmp_dir / f"input_{filename}"
            out_file = tmp_dir / f"compressed_{filename}"

            in_file.write_bytes(file_bytes)

            duration = await cls.get_duration(in_file)
            logger.info("Probed media duration for %s: %s seconds", filename, duration)

            if is_video:
                success = await cls._compress_video_pipeline(
                    in_file, out_file, duration, target_max_bytes
                )
            else:
                success = await cls._compress_audio_pipeline(
                    in_file, out_file, duration, target_max_bytes
                )

            if success and out_file.is_file():
                comp_bytes = out_file.read_bytes()
                comp_mb = len(comp_bytes) / (1024 * 1024)
                if len(comp_bytes) <= target_max_bytes:
                    logger.info(
                        "Successfully compressed '%s' from %.2f MB to %.2f MB",
                        filename, orig_mb, comp_mb,
                    )
                    if progress_reporter:
                        try:
                            await progress_reporter.update(
                                f"✅ **[FFmpeg]** 壓縮完成 ({orig_mb:.1f} MB → {comp_mb:.1f} MB)！準備發送...",
                                force=True,
                            )
                        except Exception:
                            pass
                    return comp_bytes, True, f"已自動壓縮至 {comp_mb:.2f} MB (原大小 {orig_mb:.2f} MB)"

                logger.warning(
                    "Compressed '%s' is %.2f MB, still exceeding limit %.2f MB.",
                    filename, comp_mb, target_max_bytes / (1024 * 1024),
                )

        # Fallback if compression could not fit under limit
        return (
            file_bytes,
            False,
            f"無法在合理畫質下壓縮至 25 MB 以下 (目前大小 {orig_mb:.2f} MB)。",
        )

    @classmethod
    async def _compress_video_pipeline(
        cls,
        in_path: Path,
        out_path: Path,
        duration: Optional[float],
        target_max_bytes: int,
    ) -> bool:
        """Compress video file targeting target_max_bytes."""
        # Target ~90% of max size for muxing overhead safety
        effective_budget_bits = target_max_bytes * 8 * 0.90

        if duration and duration > 0:
            audio_kbps = 96 if duration > 300 else 128
            total_budget_kbps = effective_budget_bits / duration / 1000.0
            video_kbps = int(total_budget_kbps - audio_kbps)
            video_kbps = max(100, video_kbps)
        else:
            audio_kbps = 96
            video_kbps = 700

        # Scale resolution dynamically based on available video bitrate
        if video_kbps < 350:
            scale_filter = "scale='min(640,iw)':-2"
        elif video_kbps < 850:
            scale_filter = "scale='min(854,iw)':-2"
        elif video_kbps < 2200:
            scale_filter = "scale='min(1280,iw)':-2"
        else:
            scale_filter = "scale='min(1920,iw)':-2"

        cmd = [
            "ffmpeg", "-y",
            "-i", str(in_path),
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-b:v", f"{video_kbps}k",
            "-maxrate", f"{int(video_kbps * 1.35)}k",
            "-bufsize", f"{int(video_kbps * 2)}k",
            "-vf", scale_filter,
            "-c:a", "aac",
            "-b:a", f"{audio_kbps}k",
            "-movflags", "+faststart",
            str(out_path),
        ]

        logger.debug("Running FFmpeg video compression: %s", " ".join(cmd))
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            logger.error("FFmpeg video compression failed: %s", stderr.decode()[:400])
            return False

        # If slightly over budget, run second aggressive pass
        if out_path.is_file() and out_path.stat().st_size > target_max_bytes:
            logger.info("Video first pass slightly over target (%.2f MB). Running second pass...", out_path.stat().st_size / (1024 * 1024))
            pass2_out = in_path.parent / f"pass2_{out_path.name}"
            reduced_v_kbps = max(80, int(video_kbps * 0.75))
            cmd2 = [
                "ffmpeg", "-y",
                "-i", str(out_path),
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-b:v", f"{reduced_v_kbps}k",
                "-vf", "scale='min(640,iw)':-2",
                "-c:a", "aac",
                "-b:a", "64k",
                "-movflags", "+faststart",
                str(pass2_out),
            ]
            proc2 = await asyncio.create_subprocess_exec(*cmd2, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            await proc2.communicate()
            if proc2.returncode == 0 and pass2_out.is_file():
                pass2_out.replace(out_path)

        return out_path.is_file() and out_path.stat().st_size <= target_max_bytes

    @classmethod
    async def _compress_audio_pipeline(
        cls,
        in_path: Path,
        out_path: Path,
        duration: Optional[float],
        target_max_bytes: int,
    ) -> bool:
        """Compress audio file to MP3 targeting target_max_bytes."""
        effective_budget_bits = target_max_bytes * 8 * 0.92

        if duration and duration > 0:
            target_kbps = int((effective_budget_bits / duration) / 1000.0)
            target_kbps = max(32, min(320, target_kbps))
        else:
            target_kbps = 128

        cmd = [
            "ffmpeg", "-y",
            "-i", str(in_path),
            "-vn",
            "-c:a", "libmp3lame",
            "-b:a", f"{target_kbps}k",
            str(out_path),
        ]

        logger.debug("Running FFmpeg audio compression: %s", " ".join(cmd))
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            logger.error("FFmpeg audio compression failed: %s", stderr.decode()[:400])
            return False

        return out_path.is_file() and out_path.stat().st_size <= target_max_bytes

