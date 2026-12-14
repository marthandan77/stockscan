"""Publish the static dashboard when Hugging Face credentials are configured."""
import os
from pathlib import Path
from urllib.parse import urlparse


def normalize_space_id(value: str) -> str:
    """Accept either namespace/name or a copied Hugging Face Space URL."""
    value = value.strip().rstrip("/")
    if value.startswith(("https://", "http://")):
        parsed = urlparse(value)
        if parsed.netloc.lower() not in {"huggingface.co", "www.huggingface.co"}:
            raise ValueError("HF_SPACE_ID URL must be on huggingface.co")
        path = parsed.path.strip("/")
        if path.startswith("spaces/"):
            path = path[len("spaces/"):]
        value = path
    elif value.startswith("hf://spaces/"):
        value = value[len("hf://spaces/"):]
    elif value.startswith("spaces/"):
        value = value[len("spaces/"):]
    if value.endswith(".git"):
        value = value[:-4]
    parts = value.split("/")
    if len(parts) != 2 or any(not part or not all(c.isalnum() or c in "._-" for c in part) for part in parts):
        raise ValueError("HF_SPACE_ID must be owner/space-name or a Hugging Face Space URL")
    return value


def main() -> int:
    token = os.getenv("HF_TOKEN", "").strip()
    raw_space_id = os.getenv("HF_SPACE_ID", "").strip()
    if not token or not raw_space_id:
        print("Hugging Face deployment skipped: set HF_TOKEN and HF_SPACE_ID repository secrets to enable it.")
        return 0
    space_id = normalize_space_id(raw_space_id)

    from huggingface_hub import HfApi

    root = Path(__file__).resolve().parents[1]
    api = HfApi(token=token)
    api.create_repo(repo_id=space_id, repo_type="space", space_sdk="static", exist_ok=True)
    api.upload_folder(
        folder_path=str(root / "site"),
        repo_id=space_id,
        repo_type="space",
        token=token,
        commit_message="Deploy volatility harvest dashboard",
    )
    print(f"Published site/ to Hugging Face Space {space_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
