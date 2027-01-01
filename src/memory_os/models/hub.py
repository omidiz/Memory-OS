"""Model files: downloaded once from the Hugging Face Hub, at a pinned commit, then only read from disk."""

from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

from huggingface_hub import hf_hub_download  # noqa: E402
from huggingface_hub.utils import LocalEntryNotFoundError  # noqa: E402

downloading: set[str] = set()  # names of the files on their way, for the web app


def fetch(repo: str, name: str, revision: str) -> str:
    """The local path of a model file. Contacts the network only when the file is not there yet."""
    try:
        return hf_hub_download(repo, name, revision=revision, local_files_only=True)
    except LocalEntryNotFoundError:
        downloading.add(name)
        try:
            return hf_hub_download(repo, name, revision=revision)
        finally:
            downloading.discard(name)
