"""The test-count tables: collection parsing, rendering, README markers and freshness.

Checks: Parsing `pytest --collect-only` output (parametrized ids containing `::` and `[`,
class-based tests, noise lines), sections and sort order, function vs case counts, docstring
summary and Checks text, Markdown escaping, marker replacement that leaves the rest of the
file alone, missing markers, write/check round trip on a temporary tests folder, and the real
README tables being up to date.
"""
import pytest

from tests import counts

SAMPLE = """\
tests/unit/test_a.py::test_one
tests/unit/test_a.py::test_two[x-1]
tests/unit/test_a.py::test_two[x::y[2]]
tests/unit/test_b.py::TestThing::test_method
tests/integration/test_c.py::test_live
tests/network/test_d.py::test_drop[reset]
tests/network/test_d.py::test_drop[hang]

7 tests collected in 0.05s
warnings: something unrelated::with colons
"""


@pytest.fixture
def files():
    fs = counts.parse_collection(SAMPLE)
    for f in fs.values():
        f.summary, f.checks = f"Summary of {f.name}.", f"Details | of {f.name}."
    return fs


def test_parse_counts_cases_and_functions(files):
    a = files["tests/unit/test_a.py"]
    assert (a.cases, a.tests) == (3, 2)  # parametrized ids with :: and [ stay one function
    assert files["tests/unit/test_b.py"].functions == {"TestThing::test_method"}
    assert files["tests/network/test_d.py"].cases == 2 and files["tests/network/test_d.py"].tests == 1
    assert set(files) == {"tests/unit/test_a.py", "tests/unit/test_b.py", "tests/integration/test_c.py",
                          "tests/network/test_d.py"}


def test_sections_in_fixed_order_and_files_by_cases(files):
    groups = counts.by_section(files)
    assert list(groups) == ["unit", "integration", "network"]
    assert [f.name for f in groups["unit"]] == ["test_a.py", "test_b.py"]


def test_render_full_has_groups_files_and_total(files):
    md = counts.render_full(files)
    assert "| **[unit](unit/)** | 2 files | **3** | **4** |" in md
    assert "| | `test_a.py` | 2 | 3 | Summary of test_a.py. |" in md
    assert "| **Total** | 4 files | **5** | **7** | |" in md
    assert counts.GENERATED_NOTE in md


def test_render_section_uses_checks_and_escapes_pipes(files):
    md = counts.render_section(files, "network")
    assert "| `test_d.py` | 1 | 2 | Details \\| of test_d.py. |" in md
    assert "| **1 files** | **1** | **2** | |" in md


def test_summary_text(files):
    out = counts.render_summary(files)
    assert out.splitlines()[1].split() == ["unit", "2", "3", "4"]
    assert out.splitlines()[-1].split() == ["total", "4", "5", "7"]


def test_describe_reads_summary_and_checks(tmp_path):
    p = tmp_path / "test_x.py"
    p.write_text('"""Short summary.\n\nChecks: one,\n  two | three.\n\nMore text.\n"""\n')
    assert counts.describe(p) == ("Short summary.", "one, two | three.")
    q = tmp_path / "test_y.py"
    q.write_text('"""Only a summary."""\n')
    assert counts.describe(q) == ("Only a summary.", "Only a summary.")
    r = tmp_path / "test_z.py"
    r.write_text("x = 1\n")
    assert counts.describe(r) == ("", "")


def test_replace_block_only_touches_the_marked_part():
    text = "before\n<!-- test-counts:start -->\nold\n<!-- test-counts:end -->\nafter\n"
    out = counts.replace_block(text, None, "NEW")
    assert out == "before\n<!-- test-counts:start -->\nNEW\n<!-- test-counts:end -->\nafter\n"
    assert counts.replace_block(out, None, "NEW") == out  # idempotent


def test_section_markers_are_separate():
    text = "<!-- test-counts:unit:start -->\nx\n<!-- test-counts:unit:end -->"
    assert "Y" in counts.replace_block(text, "unit", "Y")
    with pytest.raises(counts.CountsError):
        counts.replace_block(text, None, "Y")


@pytest.mark.parametrize("text", ["no markers", "<!-- test-counts:end -->\n<!-- test-counts:start -->"])
def test_missing_or_reversed_markers_are_errors(text):
    with pytest.raises(counts.CountsError):
        counts.replace_block(text, None, "x")


def test_write_then_check_round_trip(tmp_path, files):
    (tmp_path / "README.md").write_text("# T\n<!-- test-counts:start -->\n<!-- test-counts:end -->\n")
    (tmp_path / "unit").mkdir()
    (tmp_path / "unit" / "README.md").write_text("# U\n<!-- test-counts:unit:start -->\n<!-- test-counts:unit:end -->\n")
    (tmp_path / "network").mkdir()
    (tmp_path / "network" / "README.md").write_text("# N, no markers\n")  # left alone
    assert len(counts.stale(files, tmp_path)) == 2
    assert len(counts.write(files, tmp_path)) == 2
    assert counts.stale(files, tmp_path) == [] and counts.write(files, tmp_path) == []
    assert "test_a.py" in (tmp_path / "unit" / "README.md").read_text()
    assert (tmp_path / "network" / "README.md").read_text() == "# N, no markers\n"


def test_readme_tables_are_up_to_date():
    """Fails when tests were added or removed without regenerating the tables."""
    files = counts.collect()
    out_of_date = counts.stale(files)
    assert not out_of_date, (f"{', '.join(str(p.relative_to(counts.REPO)) for p in out_of_date)} out of date: "
                             "run python -m tests.counts --write")


def test_every_test_file_has_a_summary():
    missing = [f.path for f in counts.collect().values() if not f.summary]
    assert not missing, f"add a module docstring to: {missing}"
