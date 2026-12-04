"""Non-blocking disk sampling while the circular buffer legitimately rotates files."""

from pathlib import Path
import stat


def physical_segment_bytes(root: Path) -> int:
    total = 0
    for path in root.glob("originals/*/segment-*.ts"):
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            # Retention may remove a segment after enumeration, before this sample.
            continue
        if stat.S_ISREG(metadata.st_mode):
            total += metadata.st_size
    return total
