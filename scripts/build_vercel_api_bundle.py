"""Prepare an isolated Vercel API project without copying secrets or frontend files."""
import argparse
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]


def build_bundle(destination: Path) -> None:
    destination = destination.resolve()
    if destination.exists():
        raise ValueError("Destination must not already exist.")
    if destination == ROOT or ROOT in destination.parents:
        raise ValueError("Choose a destination outside the repository.")
    destination.mkdir(parents=True)
    try:
        for name in ("app", "migrations"):
            shutil.copytree(
                ROOT / name,
                destination / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env*", ".*"),
                symlinks=False,
            )
        for name in ("requirements.txt", "alembic.ini"):
            shutil.copy2(ROOT / name, destination / name)
        for name in ("index.py", "pyproject.toml", ".vercelignore"):
            shutil.copy2(ROOT / "deploy" / "vercel-api" / name, destination / name)
    except Exception:
        shutil.rmtree(destination)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    build_bundle(args.destination)
    print(f"Created API bundle at {args.destination.resolve()}")
