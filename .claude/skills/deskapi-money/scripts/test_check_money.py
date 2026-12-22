"""Tests for check_money.py. Run: pytest .claude/skills/deskapi-money/scripts"""

import json
import shutil
import subprocess
import textwrap
from pathlib import Path

import check_money as cm
import pytest

REPO = Path(__file__).resolve().parents[4]


def codes(src: str, path: str = "app/services/x.py") -> list[str]:
    return [f.code for f in cm.check_source(textwrap.dedent(src), path) if f.level != cm.IGNORED]


def found(src: str, path: str = "app/services/x.py") -> list[cm.Finding]:
    return cm.check_source(textwrap.dedent(src), path)


# --- money names -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "total_cents",
        "amount",
        "unit_price_cents",
        "discount",
        "VAT",
        "shipping_tax_cents",
        "refunded_cents",
        "SUPPORT_REFUND_LIMIT_CENTS",
        "price",
        "subtotal",
        "gross",
        "net_cents",
    ],
)
def test_money_names(name):
    assert cm.is_money_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "paid_at",
        "refund_id",
        "order_ids",
        "total_seconds",
        "INJECTION_RATE",
        "percent_bp",
        "quantity",
        "refund_count",
        "price_line_no",
        "ratio",
        "elapsed",
        "shipping_days",
    ],
)
def test_not_money_names(name):
    assert not cm.is_money_name(name)


# --- F101 float literals --------------------------------------------------------------------


def test_float_literal_assigned_to_money():
    assert codes("total_cents = 4.9\n") == ["F101"]


def test_float_literal_in_arithmetic_with_money():
    assert codes("x = total_cents * 1.2\n") == ["F101"]


def test_float_literal_compared_with_money():
    assert codes("ok = amount >= 50.0\n") == ["F101"]


def test_float_literal_as_money_keyword_or_dict_value_or_default():
    assert codes("f(amount_cents=10.5)\n") == ["F101"]
    assert codes('d = {"total_cents": 0.5}\n') == ["F101"]
    assert codes("def g(price=1.5): ...\n") == ["F101"]


def test_float_literal_away_from_money_is_fine():
    assert codes("RATE = 0.15\nif rng.random() < 0.25: pass\n", "scripts/seed.py") == []


# --- F102/F103 float() ------------------------------------------------------------------------


def test_float_call_on_money_is_error():
    assert codes("x = float(order.total_cents)\n") == ["F102"]
    assert codes("total = float(s)\n") == ["F102"]


def test_float_call_elsewhere_in_app_is_warning_outside_app_ignored():
    [f] = found("ratio = float(n)\n")
    assert (f.code, f.level) == ("F103", cm.WARNING)
    assert codes("ratio = float(n)\n", "scripts/tool.py") == []


# --- F104 true division -----------------------------------------------------------------------


def test_true_division_of_money():
    assert codes("eur = total_cents / 100\n") == ["F104"]
    assert codes("share = n / order.total_cents\n") == ["F104"]
    assert codes("amount /= 2\n") == ["F104"]


def test_true_division_into_a_money_target():
    assert codes("refund = a / b\n") == ["F104"]


def test_decimal_division_and_floor_division_and_paths_are_fine():
    assert codes("v = Decimal(amount_cents * bp) / Decimal(10_000)\n") == []
    assert codes("each = total_cents // n\n") == []
    assert codes('p = PROJECT_ROOT / ".local"\n', "scripts/seed.py") == []


# --- F105 round / math ------------------------------------------------------------------------


def test_round_and_math_on_money():
    assert codes("x = round(total_cents * r)\n") == ["F105"]
    assert codes("x = math.floor(amount * r)\n") == ["F105"]
    assert codes("from math import ceil\nx = ceil(price)\n") == ["F105"]


def test_round_on_non_money_is_fine():
    assert codes("pct = round(hits * 100 // n)\n") == []


# --- F106 Decimal from float ------------------------------------------------------------------


def test_decimal_from_float():
    assert codes("d = Decimal(0.1)\n") == ["F106"]
    assert codes("d = Decimal(float(x))\n") == ["F106", "F103"]  # F103: float() in app code
    assert codes("d = Decimal(a / b)\n") == ["F106"]


def test_decimal_from_str_or_int_is_fine():
    assert codes('d = Decimal("0.1")\nq = Decimal(amount_cents)\n') == []


# --- F107 float annotations -------------------------------------------------------------------


def test_float_annotations_on_money():
    assert codes("total_cents: float = 0\n") == ["F107"]
    assert codes("def f(amount: float | None): ...\n") == ["F107"]
    assert codes("def price_of(x) -> float: ...\n") == ["F107"]
    assert codes("class R(BaseModel):\n    amount_cents: Optional[float]\n") == ["F107"]


def test_float_annotation_on_non_money_is_fine():
    assert codes("ratio: float = 0\n") == []


# --- F108/F109 column types -------------------------------------------------------------------


def test_float_or_numeric_money_column():
    src = "class O(Base):\n    total_cents: Mapped[int] = mapped_column(Numeric(10, 2))\n"
    assert codes(src, "app/models/order.py") == ["F108"]
    src = 'op.add_column("orders", sa.Column("fee_cents", sa.Float()))\n'
    assert codes(src, "migrations/versions/0007_x.py") == ["F108"]


def test_integer_money_column_is_warning():
    src = 'op.add_column("orders", sa.Column("fee_cents", sa.Integer(), nullable=True))\n'
    [f] = found(src, "migrations/versions/0007_x.py")
    assert (f.code, f.level) == ("F109", cm.WARNING)


def test_bigint_money_column_and_float_non_money_column_are_fine():
    src = (
        "class O(Base):\n"
        "    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)\n"
        '    weight = Column("weight_kg", Float)\n'
    )
    assert codes(src, "app/models/order.py") == []


# --- F110 rounding mode -----------------------------------------------------------------------


def test_quantize_without_or_with_other_rounding():
    assert codes("v = d.quantize(Decimal(1))\n") == ["F110"]
    assert codes("v = d.quantize(Decimal(1), rounding=ROUND_HALF_EVEN)\n") == ["F110"]
    assert codes("v = d.quantize(Decimal(1), rounding=ROUND_HALF_UP)\n") == []
    assert codes("v = d.quantize(Decimal(1), rounding=decimal.ROUND_HALF_UP)\n") == []


# --- F111 Decimal in API schemas / F112 .2f formatting -----------------------------------------


def test_decimal_money_field_in_schema():
    src = "class Out(BaseModel):\n    total_cents: Decimal\n"
    assert codes(src, "app/schemas/orders.py") == ["F111"]
    assert codes(src, "app/services/x.py") == []


def test_float_format_of_money():
    assert codes('s = f"{total_cents:.2f}"\n') == ["F112"]
    assert codes('s = "{:.2f}".format(amount)\n') == ["F112"]
    assert codes('s = f"{ratio:.2f}"\n') == []


# --- ignore comments --------------------------------------------------------------------------


def test_ignore_with_reason_on_line_or_line_above():
    src = "eur = total_cents / 100  # money-check: ignore F104 -- display only, never stored\n"
    [f] = found(src)
    assert f.level == cm.IGNORED and "display only" in f.message
    src = "# money-check: ignore F104 -- display only\neur = total_cents / 100\n"
    assert codes(src) == []


def test_ignore_without_reason_is_itself_an_error():
    src = "eur = total_cents / 100  # money-check: ignore F104\n"
    assert sorted(codes(src)) == ["F190"]


def test_ignore_of_another_code_does_not_hide():
    src = "eur = total_cents / 100  # money-check: ignore F101 -- wrong code\n"
    assert codes(src) == ["F104"]


def test_syntax_error():
    assert codes("def (:\n") == ["F100"]


# --- findings carry a fix ---------------------------------------------------------------------


def test_every_rule_has_level_and_fix():
    for code, (level, what, fix) in cm.RULES.items():
        assert code.startswith("F") and level in (cm.ERROR, cm.WARNING) and what and fix


def test_finding_location():
    [f] = found("x = 1\ny = total_cents / 100\n")
    assert (f.line, f.path) == (2, "app/services/x.py")


# --- the real repo is clean -------------------------------------------------------------------


def test_real_repo_has_no_errors():
    files = cm.collect_all(REPO)
    assert any(p.endswith("app/services/pricing.py") for p in files)
    findings = [f for p in files for f in cm.check_file(REPO / p, p)]
    errors = [f for f in findings if f.level == cm.ERROR]
    assert errors == [], errors


def test_real_money_code_planted_bug_is_caught(tmp_path):
    src = (REPO / "app/services/pricing.py").read_text()
    bad = src.replace("tax = _half_up_bp(vat_base, VAT_RATE_BP)", "tax = round(vat_base * 0.2)", 1)
    assert bad != src
    assert {"F101", "F105"} <= set(codes(bad, "app/services/pricing.py"))


# --- CLI ---------------------------------------------------------------------------------------


def test_cli_exit_codes_and_json(tmp_path, capsys, monkeypatch):
    good = tmp_path / "good.py"
    good.write_text("total_cents = 1\n")
    bad = tmp_path / "bad.py"
    bad.write_text("total_cents = 1.0\n")
    warn = tmp_path / "warn.py"
    warn.write_text("v = d.quantize(Decimal(1))\n")
    monkeypatch.setattr(cm, "repo_root", lambda start: tmp_path)
    assert cm.main([str(good)]) == 0
    assert cm.main([str(bad)]) == 1
    assert cm.main([str(warn)]) == 0
    assert cm.main(["--strict", str(warn)]) == 1
    capsys.readouterr()
    assert cm.main(["--json", str(bad)]) == 1
    [item] = json.loads(capsys.readouterr().out)
    assert item["code"] == "F101" and item["line"] == 1 and item["fix"]


def test_cli_list_rules(capsys):
    assert cm.main(["--list-rules"]) == 0
    out = capsys.readouterr().out
    assert "F104" in out and "fix:" in out


def test_collect_all_scope():
    files = cm.collect_all(REPO)
    assert all(p.endswith(".py") for p in files)
    assert all(p.startswith(("app/", "scripts/", "migrations/")) for p in files)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_changed_files_from_git(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    (tmp_path / "app").mkdir()
    (tmp_path / "app/a.py").write_text("x = 1\n")
    (tmp_path / "README.md").write_text("x\n")
    git("add", ".")
    git("commit", "-qm", "base")
    (tmp_path / "app/a.py").write_text("x = 2\n")
    (tmp_path / "app/new file.py").write_text("x = 1\n")
    (tmp_path / "README.md").write_text("y\n")
    assert cm.changed_files(tmp_path) == ["app/a.py", "app/new file.py"]


# --- review regressions ---------------------------------------------------------------------


def test_nested_float_constant_next_to_money():
    assert codes("x = total_cents * (1 + 0.2)\n") == ["F101"]


def test_float_held_in_a_variable():
    assert codes("RATE = 0.2\ndef f(o):\n    return o.total_cents * RATE\n") == ["F101"]


def test_lambda_default():
    assert codes("f = lambda total=0.5: total\n") == ["F101"]


def test_int_of_money_times_decimal_truncates():
    [f] = found('x = int(o.total_cents * Decimal("0.2"))\n')
    assert (f.code, f.level) == ("F113", cm.WARNING)
    src = 'x = int((o.total_cents * Decimal("0.2")).quantize(Decimal(1), rounding=ROUND_HALF_UP))\n'
    assert codes(src) == []


@pytest.mark.parametrize(
    "src",
    [
        "total_pages = n / 2\n",
        "net_latency = x / 2\n",
        "total_items = n / 2\n",
        "t = cfg.total_timeout / 2\n",
        "cost_ratio = a / b\n",
        "price_share = a / b\n",
    ],
)
def test_non_money_words_next_to_money_words(src):
    assert codes(src) == []
