"""Sharding of the unit suite across CI runners."""

from pathlib import Path

import pytest

from superharness.ci_unit_shard import parse_shard, partition, unit_test_files


def _suite(tmp_path: Path, sizes: dict[str, int]) -> Path:
    for name, count in sizes.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"def test_{i}():\n    pass\n" for i in range(count)))
    return tmp_path


def test_unit_test_files_are_found_recursively_and_helpers_are_skipped(tmp_path):
    root = _suite(tmp_path, {"test_a.py": 1, "db/test_b.py": 1, "helpers.py": 3})

    assert unit_test_files(root) == [root / "db/test_b.py", root / "test_a.py"]


def test_shards_cover_every_file_exactly_once(tmp_path):
    root = _suite(tmp_path, {f"test_{i}.py": i % 7 + 1 for i in range(40)})
    shards = partition(unit_test_files(root), 3)

    assert sorted(path for shard in shards for path in shard) == unit_test_files(root)


def test_shards_are_balanced_by_test_count(tmp_path):
    root = _suite(
        tmp_path,
        {"test_big.py": 30, **{f"test_small_{i}.py": 5 for i in range(12)}},
    )
    shards = partition(unit_test_files(root), 3)
    loads = [sum(path.read_text().count("def test_") for path in s) for s in shards]

    assert max(loads) - min(loads) <= 5


def test_partition_is_deterministic(tmp_path):
    root = _suite(tmp_path, {f"test_{i}.py": 2 for i in range(9)})
    files = unit_test_files(root)

    assert partition(files, 3) == partition(list(reversed(files)), 3)


@pytest.mark.parametrize("value,expected", [("1/3", (1, 3)), ("3/3", (3, 3))])
def test_parse_shard_accepts_index_within_count(value, expected):
    assert parse_shard(value) == expected


@pytest.mark.parametrize("value", ["0/3", "4/3", "1/0", "1", "a/b", "1/3/5", ""])
def test_parse_shard_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        parse_shard(value)
