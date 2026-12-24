"""Dry-run-first scan of legacy private uploads after adding scan-state storage."""

import argparse
import re
import tempfile
from pathlib import Path

from app.config import settings
from app.database import SessionLocal
from app.malware import ScanState, get_scanner
from app.models import Submission
from app.routers.submissions import UPLOAD_DIR
from app.storage import build_storage


FILENAME = re.compile(r"scroll_[0-9]+_[0-9a-f]{8}(?:[0-9a-f]{24})?\.(?:pdf|ppt|pptx|doc|docx|md|txt|zip)\Z")


def rescan(*, apply: bool) -> dict[str, int]:
    scanner = get_scanner()
    if scanner is None:
        raise RuntimeError("Configured malware scanner is unavailable")
    storage = build_storage(local_root=UPLOAD_DIR)
    counts = {state.value: 0 for state in ScanState}
    counts["missing"] = 0
    with SessionLocal() as db:
        last_id = 0
        while True:
            batch = (
                db.query(Submission)
                .filter(Submission.id > last_id, Submission.document_url.is_not(None))
                .order_by(Submission.id)
                .limit(100)
                .all()
            )
            if not batch:
                break
            for submission in batch:
                last_id = submission.id
                prefix = "/uploads/scroll_docs/"
                document_url = submission.document_url
                filename = Path(document_url[len(prefix):]).name if document_url.startswith(prefix) else ""
                if not FILENAME.fullmatch(filename):
                    counts["failed"] += 1
                    state = ScanState.FAILED
                elif not storage.exists(filename):
                    counts["missing"] += 1
                    continue
                else:
                    with tempfile.NamedTemporaryFile(prefix="legacy-scan-", delete=False) as temporary:
                        temporary_path = Path(temporary.name)
                    try:
                        with temporary_path.open("wb") as output:
                            for chunk in storage.open_stream(filename):
                                output.write(chunk)
                        state = scanner.scan(temporary_path).state
                        counts[state.value] += 1
                    finally:
                        temporary_path.unlink(missing_ok=True)
                if apply:
                    submission.document_scan_status = state.value
            if apply:
                db.commit()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Persist scan states; default is read-only dry run")
    args = parser.parse_args()
    if settings.ENVIRONMENT.lower() != "production":
        raise SystemExit("Legacy upload scanning requires production configuration.")
    counts = rescan(apply=args.apply)
    mode = "updated" if args.apply else "dry-run results"
    print(f"Legacy upload {mode}: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items())))


if __name__ == "__main__":
    main()
