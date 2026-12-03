"""Split the unit test files into shards that run on separate CI runners.

Whole files stay together: some files kill child PIDs, which is also why xdist
runs with ``--dist loadfile``.
"""

from collections.abc import Iterable
from pathlib import Path


def unit_test_files(root: Path) -> list[Path]:
    """Return every test file below ``root``, in a stable order."""
    return sorted(root.rglob("test_*.py"))


def parse_shard(value: str) -> tuple[int, int]:
    """Parse ``"2/3"`` into ``(2, 3)``; raise ``ValueError`` when it is not valid."""
    parts = value.split("/")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ValueError(f"shard must look like INDEX/COUNT, got {value!r}")
    index, count = int(parts[0]), int(parts[1])
    if not 1 <= index <= count:
        raise ValueError(f"shard index must be between 1 and COUNT, got {value!r}")
    return index, count


def partition(files: Iterable[Path], count: int) -> list[list[Path]]:
    """Distribute ``files`` over ``count`` shards, balanced by test count.

    Largest files are placed first, each into the lightest shard so far. The
    result depends only on the file paths and contents.
    """
    weighted = sorted(
        ((path.read_text(encoding="utf-8").count("def test_"), path) for path in files),
        key=lambda item: (-item[0], item[1].as_posix()),
    )
    shards: list[list[Path]] = [[] for _ in range(count)]
    loads = [0] * count
    for weight, path in weighted:
        lightest = loads.index(min(loads))
        shards[lightest].append(path)
        loads[lightest] += max(weight, 1)
    return shards
