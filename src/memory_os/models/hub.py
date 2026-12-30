"""Model files: downloaded once from the Hugging Face Hub, at a pinned commit, then only read from disk."""

from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

from huggingface_hub import hf_hub_download  # noqa: E402
from huggingface_hub.utils import LocalEntryNotFoundError  # noqa: E402


def fetch(repo: str, name: str, revision: str) -> str:
    """The local path of a model file. Contacts the network only when the file is not there yet."""
    try:
        return hf_hub_download(repo, name, revision=revision, local_files_only=True)
    except LocalEntryNotFoundError:
        return hf_hub_download(repo, name, revision=revision)
