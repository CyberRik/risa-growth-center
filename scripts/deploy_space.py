"""Deploy the app to a Hugging Face Docker Space.

Usage: HF_TOKEN=... python scripts/deploy_space.py [--space Rik0411/risa-growth-center]
Uploads app/, data/, Dockerfile, pyproject.toml plus a Space README, sets the HF_TOKEN /
DB_BACKUP_REPO / LLM_MODEL secrets and variables, and creates the private DB backup dataset.
"""
import argparse, os, pathlib, tempfile
from huggingface_hub import HfApi

SPACE_README = """---
title: RISA Growth Center
emoji: 📈
colorFrom: gray
colorTo: yellow
sdk: docker
app_port: 7860
pinned: false
---
CampusFest Bengaluru attendee-growth command center. Source: https://github.com/CyberRik/risa-growth-center
"""

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--space", default="Rik0411/risa-growth-center")
    ap.add_argument("--db-repo", default="Rik0411/risa-growth-center-db")
    ap.add_argument("--model", default=os.environ.get("LLM_MODEL", "Qwen/Qwen3-235B-A22B-Instruct-2507"))
    a = ap.parse_args()
    tok = os.environ["HF_TOKEN"]
    api = HfApi(token=tok)
    root = pathlib.Path(__file__).resolve().parents[1]
    api.create_repo(a.space, repo_type="space", space_sdk="docker", exist_ok=True)
    api.create_repo(a.db_repo, repo_type="dataset", private=True, exist_ok=True)
    api.add_space_secret(a.space, "HF_TOKEN", tok)
    api.add_space_variable(a.space, "DB_BACKUP_REPO", a.db_repo)
    api.add_space_variable(a.space, "LLM_MODEL", a.model)
    with tempfile.TemporaryDirectory() as td:
        p = pathlib.Path(td) / "README.md"; p.write_text(SPACE_README, encoding="utf-8")
        api.upload_file(path_or_fileobj=str(p), path_in_repo="README.md", repo_id=a.space, repo_type="space")
    api.upload_folder(folder_path=str(root), repo_id=a.space, repo_type="space",
                      allow_patterns=["app/**", "data/raw/**", "strategy/model.py", "strategy/out/benchmarks.json", "Dockerfile", "pyproject.toml"],
                      ignore_patterns=["**/__pycache__/**", "**/*.pyc", "app/static/mock/**"],
                      commit_message="Deploy from GitHub main")
    print(f"https://huggingface.co/spaces/{a.space}")

if __name__ == "__main__":
    main()
