"""Regression test: the main application exposes only the synchronized main figure."""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
source = (ROOT / "app.py").read_text(encoding="utf-8")
tree = ast.parse(source)

# The advanced catalogue and multi-tab plot-selection interface must not return.
for forbidden in ("sel_legacy", "sel_adv", "Advanced plotting", "Quick-view tabs", "Publication plots (PNG export)"):
    assert forbidden not in source, f"obsolete plotting UI found: {forbidden}"

# The single retained main plot must still use the synchronized scientific stack.
assert "plot_synchronized" in source
assert 'st.header("4 · Main scientific figure")' in source
assert 'show(fig, "main_synchronized")' in source
assert "plot_roti(" not in source
assert "plot_keogram(" not in source
assert "plot_thermo_coupling(" not in source
print("MAIN-PLOT-ONLY UI REGRESSION TEST PASSED")
