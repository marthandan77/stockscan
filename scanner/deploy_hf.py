"""Publish the static dashboard when Hugging Face credentials are configured."""
import os
from pathlib import Path


def main() -> int:
    token = os.getenv("HF_TOKEN", "").strip()
    space_id = os.getenv("HF_SPACE_ID", "").strip()
    if not token or not space_id:
        print("Hugging Face deployment skipped: set HF_TOKEN and HF_SPACE_ID repository secrets to enable it.")
        return 0
    if "/" not in space_id:
        raise ValueError("HF_SPACE_ID must have the form owner/space-name")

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
