"""
One-off cleanup script to reset filings whose status is EXTRACTED or SUMMARIZED
but lack matching data/processed/{id}.txt or data/summaries/{id}.json files.
"""

import os
import sys
from collections import Counter
from pathlib import Path

# Add project root to sys.path
base_dir = Path(__file__).resolve().parent.parent
if str(base_dir) not in sys.path:
    sys.path.insert(0, str(base_dir))

from models import Filing, FilingStatus, SessionLocal


def run_cleanup():
    processed_dir = base_dir / "data" / "processed"
    summaries_dir = base_dir / "data" / "summaries"

    with SessionLocal() as session:
        filings = session.query(Filing).all()
        before_counts = Counter(f.status.value for f in filings)
        print("==================================================")
        print("BEFORE CLEANUP - Filing Counts by Status:")
        for status, count in sorted(before_counts.items()):
            print(f"  {status.upper()}: {count}")
        print(f"  TOTAL: {len(filings)}")
        print("==================================================")

        reset_count = 0
        for f in filings:
            txt_path = processed_dir / f"{f.id}.txt"
            json_path = summaries_dir / f"{f.id}.json"
            md_path = summaries_dir / f"{f.id}.md"

            has_processed = txt_path.exists()
            has_summary = json_path.exists()

            # Condition 1: status is EXTRACTED or SUMMARIZED but no processed txt exists
            # Condition 2: status is SUMMARIZED but no summary json exists
            is_orphaned = False
            reason = []

            if f.status in (FilingStatus.EXTRACTED, FilingStatus.SUMMARIZED) and not has_processed:
                is_orphaned = True
                reason.append(f"missing {txt_path.name}")

            if f.status == FilingStatus.SUMMARIZED and not has_summary:
                is_orphaned = True
                reason.append(f"missing {json_path.name}")

            if is_orphaned:
                print(f"Resetting Filing #{f.id} ({f.source_url.split('/')[-1]}): {', '.join(reason)}")
                # Reset DB state
                f.status = FilingStatus.PENDING
                f.processed_text_path = None
                f.summary_path = None
                reset_count += 1

                # Clean up any stale summary or markdown file
                if json_path.exists():
                    os.remove(json_path)
                    print(f"  Deleted stale: {json_path.name}")
                if md_path.exists():
                    os.remove(md_path)
                    print(f"  Deleted stale: {md_path.name}")

        session.commit()

        # Re-query for updated counts
        updated_filings = session.query(Filing).all()
        after_counts = Counter(f.status.value for f in updated_filings)
        print("\n==================================================")
        print(f"CLEANUP COMPLETED - {reset_count} filing(s) reset to PENDING")
        print("AFTER CLEANUP - Filing Counts by Status:")
        for status, count in sorted(after_counts.items()):
            print(f"  {status.upper()}: {count}")
        print(f"  TOTAL: {len(updated_filings)}")
        print("==================================================")


if __name__ == "__main__":
    run_cleanup()
