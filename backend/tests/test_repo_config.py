"""Repository documentation and deployment config checks."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_readme_is_utf8():
    raw = (ROOT / "README.md").read_bytes()
    assert not raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    assert b"\x00" not in raw
    text = raw.decode("utf-8")
    assert "Дарагент" in text
