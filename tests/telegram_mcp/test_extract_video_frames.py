"""Frame extraction replaces old frames only once the new ones exist."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "telegram/skills/telegram-media-inspect/scripts/extract_video_frames.sh"
)

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _extract(video: Path, output: Path, mode: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), str(video), str(output)],
        env={"PATH": os.environ["PATH"], "FRAME_MODE": mode, "FRAME_COUNT": "2"},
        capture_output=True,
        text=True,
    )


@pytest.fixture
def old_frame(tmp_path):
    frame = tmp_path / "out" / "frame-099.jpg"
    frame.parent.mkdir()
    frame.write_text("old")
    return frame


@pytest.mark.parametrize("through_symlink", [False, True])
@pytest.mark.parametrize("mode", ["count", "scenes"])
def test_new_frames_replace_old_ones(tmp_path, old_frame, mode, through_symlink):
    video = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=64x64:r=5", str(video)],
        check=True,
    )
    link = tmp_path / "link"
    link.symlink_to(old_frame.parent)
    result = _extract(video, link if through_symlink else old_frame.parent, mode)
    assert result.returncode == 0, result.stderr
    names = sorted(path.name for path in old_frame.parent.iterdir())
    assert names and all(name.startswith("frame-") for name in names)
    assert old_frame.name not in names


@pytest.mark.parametrize("name", ["frame-001.jpg", "a{}b"])
def test_unusual_output_directory_names(tmp_path, name):
    video = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=64x64:r=5", str(video)],
        check=True,
    )
    result = _extract(video, tmp_path / name, "count")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / name / "frame-001.jpg").is_file()


def test_a_failed_extraction_keeps_the_old_frames(tmp_path, old_frame):
    video = tmp_path / "broken.mp4"
    video.write_text("not a video")
    assert _extract(video, old_frame.parent, "interval").returncode != 0
    assert [path.name for path in old_frame.parent.iterdir()] == [old_frame.name]
