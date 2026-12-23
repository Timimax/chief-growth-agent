"""Turns a concept and a script into a captioned video ad in two shapes.

    four scene prompts -> four clips -> join -> voiceover -> captions -> 9:16 and 16:9

Clips are the expensive part, so this is where the spend gate sits. Finished
clips are kept: if clip 3 fails, a retry pays for clips 3 and 4 only.

The model calls are passed in as functions. That keeps this file testable
without a network, a key or a bill.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable

from .costs import Estimator, SpendGate

# Changing the shot size each time makes the cuts look intended.
SHOTS = ("extreme close-up", "wide establishing shot", "medium shot", "medium close-up")
CLIP_SECONDS = 8

ClipMaker = Callable[[str, Path], None]    # (prompt, where to save the clip)
VoiceMaker = Callable[[str, Path], None]   # (script, where to save the audio)


def scene_prompts(concept: str, style: str) -> list[str]:
    """One prompt per clip: cooler light in the first half, warmer in the second."""
    return [f"{shot}. {concept}. {'Cool' if i < 2 else 'Warm'} light. {style}"
            for i, shot in enumerate(SHOTS)]


def build_srt(script: str, duration: float, max_words: int = 3) -> str:
    """Captions timed from the script we already have.

    Speech-to-text misheard words over background sound. Spreading the known
    script across the voiceover's length cannot misspell anything.
    """
    words = script.split()
    if not words:
        return ""
    each = duration / len(words)

    def stamp(seconds: float) -> str:
        ms = round(seconds * 1000)
        return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    cards = []
    for i in range(0, len(words), max_words):
        chunk = words[i:i + max_words]
        cards.append(f"{len(cards) + 1}\n{stamp(i * each)} --> {stamp((i + len(chunk)) * each)}\n"
                     f"{' '.join(chunk).upper()}\n")
    return "\n".join(cards)


def _ffmpeg(*args: str, cwd: Path) -> None:
    result = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], cwd=cwd,
                            capture_output=True, text=True, timeout=600)
    if result.returncode:
        raise RuntimeError(f"ffmpeg failed: {result.stderr[-400:]}")


def _duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                          "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    return float(out.stdout)


def finish(clips: list[Path], voice: Path, script: str, folder: Path) -> tuple[Path, Path]:
    """Free local editing. Returns the portrait and landscape versions."""
    (folder / "clips.txt").write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    _ffmpeg("-f", "concat", "-safe", "0", "-i", "clips.txt", "-c", "copy", "joined.mp4", cwd=folder)
    (folder / "captions.srt").write_text(build_srt(script, _duration(voice)), encoding="utf-8")
    # Relative names avoid the Windows path escaping that breaks the subtitles filter.
    _ffmpeg("-i", "joined.mp4", "-i", voice.name, "-vf",
            "subtitles=captions.srt:force_style='FontSize=13,Bold=1,Outline=2,Alignment=2,MarginV=50'",
            "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-shortest", "portrait.mp4", cwd=folder)
    # The portrait video sits on a blurred copy of itself instead of black bars.
    _ffmpeg("-i", "portrait.mp4", "-filter_complex",
            "[0:v]split=2[bg][fg];[bg]scale=1920:1080:force_original_aspect_ratio=increase,"
            "crop=1920:1080,gblur=sigma=20[b];[fg]scale=-2:1080[p];[b][p]overlay=(W-w)/2:(H-h)/2[out]",
            "-map", "[out]", "-map", "0:a", "-c:a", "copy", "landscape.mp4", cwd=folder)
    return folder / "portrait.mp4", folder / "landscape.mp4"


def make_ad(concept: str, script: str, folder: Path, *, gate: SpendGate, estimator: Estimator,
            model: str, make_clip: ClipMaker, make_voice: VoiceMaker, run_id: str,
            style: str = "Natural, realistic.") -> tuple[Path, Path]:
    """Make one ad, asking the spend gate before each clip."""
    folder.mkdir(parents=True, exist_ok=True)
    clips = []
    for number, prompt in enumerate(scene_prompts(concept, style), start=1):
        clip = folder / f"clip{number}.mp4"
        clips.append(clip)
        if clip.is_file():
            continue  # already paid for
        cost = estimator.video(model, clips=1, seconds_per_clip=CLIP_SECONDS,
                               resolution="720p", audio=False)
        part = folder / f"clip{number}.part.mp4"
        with gate.spend(cost, run_id=run_id, description=f"video clip {number} of {len(SHOTS)}"):
            make_clip(prompt, part)
        part.replace(clip)
    voice = folder / "voice.wav"
    make_voice(script, voice)
    return finish(clips, voice, script, folder)
