"""Paths and process-wide configuration for the ATLAS engine.

All user data lives under one data directory (default:
~/Library/Application Support/ATLAS). Tests override it with ATLAS_DATA_DIR.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "ATLAS"
ENGINE_VERSION = "0.1.0"


def default_data_dir() -> Path:
    env = os.environ.get("ATLAS_DATA_DIR")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Library" / "Application Support" / APP_NAME


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def db(self) -> Path:
        return self.root / "atlas.db"

    @property
    def backups(self) -> Path:
        return self.root / "backups"

    @property
    def notebook_files(self) -> Path:
        return self.root / "notebook"

    @property
    def exports(self) -> Path:
        return self.root / "exports"

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def handwritten(self) -> Path:
        """Handwritten-note documents: one folder per document with <name>.tex, <name>.pdf, pages, figures."""
        return self.root / "handwritten"

    @property
    def hw_profile(self) -> Path:
        """Personal handwriting profile: confirmed sample crops (training data)."""
        return self.root / "handwriting-profile"

    def ensure(self) -> "Paths":
        for p in (self.root, self.backups, self.notebook_files, self.exports, self.cache, self.logs, self.handwritten,
                  self.hw_profile):
            p.mkdir(parents=True, exist_ok=True)
        return self


def get_paths() -> Paths:
    return Paths(default_data_dir()).ensure()


OLLAMA_URL = os.environ.get("ATLAS_OLLAMA_URL", "http://127.0.0.1:11434")

# Path to the Swift Vision OCR helper. The app passes it in via env; in a dev
# checkout we fall back to the SwiftPM build output.
def vision_helper_path() -> Path | None:
    env = os.environ.get("ATLAS_VISION_HELPER")
    if env and Path(env).exists():
        return Path(env)
    repo = Path(__file__).resolve().parents[2]
    for cand in (
        repo / "app" / ".build" / "release" / "atlas-vision",
        repo / "app" / ".build" / "debug" / "atlas-vision",
        repo / "app" / ".build" / "arm64-apple-macosx" / "release" / "atlas-vision",
        repo / "app" / ".build" / "arm64-apple-macosx" / "debug" / "atlas-vision",
    ):
        if cand.exists():
            return cand
    return None
