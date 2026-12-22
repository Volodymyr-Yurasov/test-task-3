"""Tests for check_migration.py. Run: pytest .claude/skills/deskapi-migrations/scripts"""

import json
import shutil
import subprocess
from pathlib import Path
from textwrap import dedent

import check_migration as cm
import pytest

REPO = Path(__file__).resolve().parents[4]
SKILL = Path(__file__).resolve().parents[1]

HEADER = "import sqlalchemy as sa\nfrom alembic import op\n\n" + (
    'revision = "0007"\ndown_revision = "0006"\n\n'
)
LT = "    op.execute(\"SET lock_timeout = '5s'\")\n"  # silences M191 where it isn't the point
PREV = 'revision = "0006"\ndown_revision = None\n'
DOWN = "\n\ndef downgrade():\n    op.drop_column('orders', 'x')\n"


def run(tmp_path: Path, body: str, *, header: str = HEADER, down: str = DOWN, **kw):
    d = tmp_path / "versions"
    d.mkdir(exist_ok=True)
    (d / "0006_prev.py").write_text(PREV)
    p = d / "0007_new.py"
    p.write_text(header + dedent(body) + down)
    return cm.check_text(p.read_text(), p, **kw)


def codes(findings) -> list[str]:
    return [f.code for f in findings if f.level != cm.IGNORED]


# --- indexes ----------------------------------------------------------------------------------


def test_plain_index_on_big_table(tmp_path):
    f = run(tmp_path, "def upgrade():\n    op.create_index('ix', 'orders', ['paid_at'])\n")
    assert codes(f) == ["M120"]
    assert f[0].line == 8 and "orders" in f[0].message and f[0].hint


def test_plain_index_on_small_or_new_table_is_fine(tmp_path):
    assert (
        codes(run(tmp_path, "def upgrade():\n    op.create_index('ix', 'users', ['email'])\n"))
        == []
    )
    body = """\
    def upgrade():
        op.create_table('notes', sa.Column('id', sa.BigInteger(), primary_key=True))
        op.create_index('ix', 'notes', ['id'])
    """
    assert codes(run(tmp_path, body)) == []


def test_concurrently_outside_autocommit_block(tmp_path):
    body = (
        "def upgrade():\n    op.create_index('ix', 'orders', ['a'], postgresql_concurrently=True)\n"
    )
    assert "M121" in codes(run(tmp_path, body))


def test_concurrently_in_autocommit_block_with_rerun_guard_is_clean(tmp_path):
    body = """\
    def upgrade():
        with op.get_context().autocommit_block():
            op.create_index('ix', 'orders', ['a'], postgresql_concurrently=True, if_not_exists=True)
            assert op.get_bind().execute(sa.text("SELECT indisvalid FROM pg_index")).scalar()
    """
    assert codes(run(tmp_path, body)) == []


def test_concurrently_without_rerun_guard(tmp_path):
    body = """\
    def upgrade():
        with op.get_context().autocommit_block():
            op.create_index('ix', 'orders', ['a'], postgresql_concurrently=True)
    """
    assert "M122" in codes(run(tmp_path, body))


def test_sql_index_rules(tmp_path):
    body = 'def upgrade():\n    op.execute("CREATE INDEX ix_a ON audit_log (created_at)")\n'
    assert codes(run(tmp_path, body)) == ["M120"]
    body = 'def upgrade():\n    op.execute("CREATE UNIQUE INDEX CONCURRENTLY ix ON orders (a)")\n'
    assert "M121" in codes(run(tmp_path, body))
    body = f'def upgrade():\n{LT}    op.execute("DROP INDEX ix_old")\n'
    assert codes(run(tmp_path, body)) == ["M123"]


# --- columns ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "column,expected",
    [
        ("sa.Column('x', sa.Integer(), nullable=False)", ["M130"]),
        ("sa.Column('x', sa.Integer(), nullable=False, server_default=sa.text('0'))", []),
        ("sa.Column('x', sa.Integer())", []),
        ("sa.Column('x', sa.Uuid(), server_default=sa.text('gen_random_uuid()'))", ["M131"]),
        ("sa.Column('x', sa.DateTime(), server_default=sa.func.clock_timestamp())", ["M131"]),
        ("sa.Column('x', sa.DateTime(), server_default=sa.func.now())", []),  # stable: no rewrite
        ("sa.Column('x', sa.BigInteger(), sa.Identity())", ["M131"]),
    ],
)
def test_add_column(tmp_path, column, expected):
    body = f"def upgrade():\n{LT}    op.add_column('orders', {column})\n"
    assert codes(run(tmp_path, body)) == expected


@pytest.mark.parametrize(
    "sql,expected",
    [
        ("ALTER TABLE orders ADD COLUMN x INT NOT NULL", ["M130"]),
        ("ALTER TABLE orders ADD COLUMN IF NOT EXISTS x BIGINT NOT NULL DEFAULT 0", []),
        ("ALTER TABLE orders ADD COLUMN x TIMESTAMPTZ DEFAULT clock_timestamp()", ["M131"]),
        ("ALTER TABLE audit_log ADD COLUMN n BIGSERIAL", ["M131"]),
        ("ALTER TABLE orders ALTER COLUMN note TYPE text", ["M140"]),
        ("ALTER TABLE orders ALTER COLUMN note SET DATA TYPE varchar(10)", ["M140"]),
        ("ALTER TABLE orders ALTER COLUMN note SET NOT NULL", ["M141"]),
        ("ALTER TABLE users ALTER COLUMN note SET NOT NULL", []),
        ("ALTER TABLE orders RENAME COLUMN a TO b", ["M142"]),
        ("ALTER TABLE orders DROP COLUMN legacy", ["M160"]),
    ],
)
def test_sql_alter_table(tmp_path, sql, expected):
    body = f"def upgrade():\n{LT}    op.execute({sql!r})\n"
    assert codes(run(tmp_path, body)) == expected


def test_alter_column_rules(tmp_path):
    lt = "    op.execute(\"SET lock_timeout = '5s'\")\n"
    body = "def upgrade():\n" + lt + "    op.alter_column('orders', 'n', type_=sa.Text())\n"
    assert codes(run(tmp_path, body)) == ["M140"]
    body = "def upgrade():\n" + lt + "    op.alter_column('orders', 'n', nullable=False)\n"
    assert codes(run(tmp_path, body)) == ["M141"]
    body = "def upgrade():\n" + lt + "    op.alter_column('users', 'n', nullable=False)\n"
    assert codes(run(tmp_path, body)) == []
    body = "def upgrade():\n" + lt + "    op.alter_column('users', 'n', new_column_name='m')\n"
    assert codes(run(tmp_path, body)) == ["M142"]


# --- constraints ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "stmt,expected",
    [
        ("op.create_check_constraint('c', 'orders', 'a >= 0')", ["M150"]),
        ("op.create_check_constraint('c', 'orders', 'a >= 0', postgresql_not_valid=True)", []),
        ("op.create_check_constraint('c', 'promo_codes', 'a >= 0')", []),
        ("op.create_foreign_key('fk', 'refunds', 'users', ['u'], ['id'])", ["M151"]),
        ("op.create_unique_constraint('uq', 'payments', ['ref'])", ["M152"]),
        ('op.execute("ALTER TABLE orders ADD CONSTRAINT c CHECK (a >= 0)")', ["M150"]),
        ('op.execute("ALTER TABLE orders ADD CONSTRAINT c CHECK (a >= 0) NOT VALID")', []),
        ('op.execute("ALTER TABLE refunds ADD FOREIGN KEY (u) REFERENCES users")', ["M151"]),
        ('op.execute("ALTER TABLE refunds ADD FOREIGN KEY (u) REFERENCES users NOT VALID")', []),
        ('op.execute("ALTER TABLE payments ADD CONSTRAINT u UNIQUE (ref)")', ["M152"]),
        ('op.execute("ALTER TABLE payments ADD CONSTRAINT u UNIQUE USING INDEX ix_ref")', []),
        ('op.execute("ALTER TABLE orders VALIDATE CONSTRAINT c")', []),
    ],
)  # fmt: skip
def test_constraints(tmp_path, stmt, expected):
    body = f"def upgrade():\n    op.execute(\"SET lock_timeout = '5s'\")\n    {stmt}\n"
    assert codes(run(tmp_path, body)) == expected


def test_constraint_in_helper_reached_from_upgrade(tmp_path):
    body = """\
    def _add(name, cond):
        op.execute(f"ALTER TABLE orders ADD CONSTRAINT ck_{name} CHECK ({cond})")


    def _unused():
        op.execute("ALTER TABLE orders ADD CONSTRAINT x CHECK (b > 0)")


    def upgrade():
        _add("a", "a >= 0")
    """
    f = run(tmp_path, body)
    # _unused is never called: still checked, as if upgrade() called it (fail safe)
    assert sorted(codes(f)) == ["M150", "M150", "M191"]
    assert {x.line for x in f if x.code == "M150"} == {8, 12}


def test_unknown_table_counts_as_big(tmp_path):
    body = 'def upgrade():\n    op.execute(f"CREATE INDEX ix ON {TABLE} (a)")\n'
    assert codes(run(tmp_path, body)) == ["M120"]


def test_module_constants_and_text_are_resolved(tmp_path):
    body = """\
    TABLE = "orders"
    DDL = sa.text(f"CREATE INDEX ix ON {TABLE} (a)")


    def upgrade():
        op.execute(DDL)
    """
    f = run(tmp_path, body)
    assert codes(f) == ["M120"] and "(DDL)" in f[0].message


# --- data migrations --------------------------------------------------------------------------

BACKFILL = 'BACKFILL = sa.text("UPDATE orders SET x = 0 WHERE id >= :lo AND id < :hi")\n\n\n'


def test_unbatched_update_and_delete(tmp_path):
    body = BACKFILL + "def upgrade():\n    op.execute(BACKFILL)\n"
    assert codes(run(tmp_path, body)) == ["M170"]
    body = 'def upgrade():\n    op.execute("DELETE FROM audit_log WHERE created_at < now()")\n'
    assert codes(run(tmp_path, body)) == ["M170"]


def test_batched_update_outside_autocommit(tmp_path):
    body = BACKFILL + (
        "def upgrade():\n    conn = op.get_bind()\n    for lo in range(0, 100, 10):\n"
        "        conn.execute(BACKFILL, {'lo': lo, 'hi': lo + 10})\n"
    )
    assert codes(run(tmp_path, body)) == ["M171"]


def test_batched_update_in_autocommit_is_clean(tmp_path):
    body = BACKFILL + (
        "def upgrade():\n    with op.get_context().autocommit_block():\n"
        "        conn = op.get_bind()\n        for lo in range(0, 100, 10):\n"
        "            conn.execute(BACKFILL, {'lo': lo, 'hi': lo + 10})\n"
    )
    assert codes(run(tmp_path, body)) == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM orders WHERE id = 1 FOR UPDATE",
        "INSERT INTO users (a) VALUES (1) ON CONFLICT (a) DO UPDATE SET a = 1",
        "UPDATE users SET name = lower(name)",
        "ALTER TABLE x ADD CONSTRAINT f FOREIGN KEY (a) REFERENCES orders ON UPDATE CASCADE",
    ],
)
def test_update_lookalikes_are_not_backfills(tmp_path, sql):
    body = f"def upgrade():\n    op.create_table('x')\n    op.execute({sql!r})\n"
    assert "M170" not in codes(run(tmp_path, body))


@pytest.mark.parametrize(
    "sql,expected",
    [
        ("VACUUM FULL orders", ["M181"]),
        ("TRUNCATE audit_log", ["M181"]),
        ("LOCK TABLE orders IN ACCESS EXCLUSIVE MODE", ["M181"]),
        ("REINDEX TABLE orders", ["M181"]),
        ("REINDEX TABLE CONCURRENTLY orders", []),
    ],
)
def test_heavy_statements(tmp_path, sql, expected):
    assert codes(run(tmp_path, f"def upgrade():\n    op.execute({sql!r})\n")) == expected


# --- whole-file rules -------------------------------------------------------------------------


def test_app_import(tmp_path):
    body = "from app.models import Order\n\n\ndef upgrade():\n    pass\n"
    assert codes(run(tmp_path, body)) == ["M190"]


def test_lock_timeout(tmp_path):
    add = "    op.add_column('orders', sa.Column('x', sa.Integer()))\n"
    assert codes(run(tmp_path, "def upgrade():\n" + add)) == ["M191"]
    assert codes(run(tmp_path, "def upgrade():\n" + add, env_lock_timeout=True)) == []
    small = "def upgrade():\n    op.add_column('users', sa.Column('x', sa.Integer()))\n"
    assert codes(run(tmp_path, small)) == []


def test_non_idempotent_step_before_autocommit(tmp_path):
    body = """\
    def upgrade():
        op.execute("SET lock_timeout = '5s'")
        op.execute("ALTER TABLE orders ADD COLUMN x INT")
        with op.get_context().autocommit_block():
            op.execute("ALTER TABLE orders VALIDATE CONSTRAINT c")
    """
    assert codes(run(tmp_path, body)) == ["M192"]
    assert codes(run(tmp_path, body.replace("ADD COLUMN x", "ADD COLUMN IF NOT EXISTS x"))) == []


@pytest.mark.parametrize(
    "down,expected",
    [
        ("", ["M110"]),
        ('\n\ndef downgrade():\n    """Nothing."""\n    pass\n', ["M110"]),
        ('\n\ndef downgrade():\n    raise NotImplementedError("data is gone")\n', []),
    ],
)
def test_downgrade(tmp_path, down, expected):
    assert codes(run(tmp_path, "def upgrade():\n    pass\n", down=down)) == expected


def test_revision_chain(tmp_path):
    assert codes(
        run(tmp_path, "def upgrade():\n    pass\n", header="from alembic import op\n")
    ) == ["M101"]
    bad = HEADER.replace('down_revision = "0006"', 'down_revision = "0005"')
    f = run(tmp_path, "def upgrade():\n    pass\n", header=bad)
    assert codes(f) == ["M102"] and "0005" in f[0].message
    (tmp_path / "versions" / "0007_other.py").write_text(
        'revision = "0007b"\ndown_revision = "0006"\n'
    )
    f = run(tmp_path, "def upgrade():\n    pass\n")
    assert codes(f) == ["M102"] and "two heads" in f[0].message


def test_syntax_error(tmp_path):
    assert codes(run(tmp_path, "def upgrade(:\n")) == ["M100"]


def test_ignore_comment_with_reason(tmp_path):
    body = (
        "def upgrade():\n    op.execute(\"SET lock_timeout = '5s'\")\n"
        "    # migration-check: ignore M141 -- reservations is emptied first\n"
        "    op.alter_column('reservations', 'n', nullable=False)\n"
    )
    f = run(tmp_path, body)
    assert codes(f) == []
    assert f[0].level == cm.IGNORED and "emptied first" in f[0].message


def test_ignore_comment_without_reason(tmp_path):
    body = (
        "def upgrade():\n    op.execute(\"SET lock_timeout = '5s'\")\n"
        "    op.alter_column('reservations', 'n', nullable=False)  # migration-check: ignore M141\n"
    )
    assert sorted(codes(run(tmp_path, body))) == ["M141", "M199"]


def test_downgrade_is_checked_only_for_breakage(tmp_path):
    down = (
        "\n\ndef downgrade():\n    op.drop_column('orders', 'x')\n"
        "    op.create_check_constraint('c', 'orders', 'a > 0')\n"
        "    op.create_index('ix', 'orders', ['a'], postgresql_concurrently=True)\n"
    )
    assert codes(run(tmp_path, "def upgrade():\n    pass\n", down=down)) == ["M121"]


# --- review regressions: SQL the checker used to skip, contexts, multi-action ALTER ----------


@pytest.mark.parametrize(
    "body",
    [
        "def upgrade():\n    sql = 'UPDATE orders SET x = 0'\n    op.execute(sql)\n",
        'def upgrade():\n    op.execute(textwrap.dedent("""\n    UPDATE orders SET x = 0"""))\n',
        "def upgrade():\n    op.execute(sa.text('UPDATE orders SET x = :v').bindparams(v=0))\n",
        "def upgrade():\n    op.execute('UPDATE %s SET x = 0' % TABLE)\n",
        "def upgrade():\n    op.execute('UPDATE {} SET x = 0'.format(TABLE))\n",
        "SQL: str = 'UPDATE orders SET x = 0'\n\n\ndef upgrade():\n    op.execute(SQL)\n",
        "def upgrade():\n    op.get_bind().exec_driver_sql('UPDATE orders SET x = 0')\n",
        "def upgrade():\n    op.execute(sa.table('orders', sa.column('x')).update().values(x=0))\n",
        "T = sa.table('audit_log')\n\n\ndef upgrade():\n    op.execute(sa.delete(T))\n",
        "def upgrade():\n    def fill(c):\n"
        "        c.execute(sa.text('UPDATE orders SET x = 0'))\n\n"
        "    fill(op.get_bind())\n",
    ],
)
def test_sql_in_other_shapes_is_still_checked(tmp_path, body):
    assert codes(run(tmp_path, body)) == ["M170"]


def test_format_with_known_values_is_resolved(tmp_path):
    sql = "'ALTER TABLE {} ADD y int NOT NULL'.format('orders')"
    body = f"def upgrade():\n{LT}    op.execute({sql})\n"
    f = run(tmp_path, body)
    assert codes(f) == ["M130"] and "orders" in f[0].message
    small = body.replace("'orders'", "'users'")
    assert codes(run(tmp_path, small)) == ["M130"]  # NOT NULL without default fails anywhere


def test_unreadable_sql_is_a_warning_not_a_pass(tmp_path):
    f = run(tmp_path, "def upgrade():\n    op.execute(build_sql())\n")
    assert codes(f) == ["M172"] and f[0].level == cm.WARNING
    seq = "def upgrade():\n    op.execute(sa.schema.CreateSequence(sa.Sequence('s')))\n"
    assert codes(run(tmp_path, seq)) == []


def test_batch_alter_table_operations(tmp_path):
    body = """\
    def upgrade():
        op.execute("SET lock_timeout = '5s'")
        with op.batch_alter_table('orders') as b:
            b.add_column(sa.Column('x', sa.Integer(), nullable=False))
            b.alter_column('y', type_=sa.Text())
            b.create_index('ix', ['a'])
    """
    assert sorted(codes(run(tmp_path, body))) == ["M120", "M130", "M140"]
    small = body.replace("'orders'", "'users'")
    assert codes(run(tmp_path, small)) == ["M130"]
    recreate = (
        "def upgrade():\n    with op.batch_alter_table('orders', recreate='always') as b:\n"
        "        b.drop_constraint('c')\n"
    )
    assert sorted(codes(run(tmp_path, recreate))) == ["M140", "M191"]


def test_helpers_run_in_the_callers_context(tmp_path):
    body = """\
    def _index():
        op.create_index('ix', 'orders', ['a'], postgresql_concurrently=True, if_not_exists=True)
        op.get_bind().execute(sa.text("SELECT indisvalid FROM pg_index"))


    def _one_batch(conn, lo):
        conn.execute(sa.text("UPDATE orders SET x = 0 WHERE id >= :lo"), {"lo": lo})


    def upgrade():
        with op.get_context().autocommit_block():
            _index()
            conn = op.get_bind()
            for lo in range(0, 100, 10):
                _one_batch(conn, lo)
    """
    assert codes(run(tmp_path, body)) == []
    outside = body.replace("            _index()\n", "").replace(
        "    def upgrade():\n", "    def upgrade():\n        _index()\n"
    )
    assert "M121" in codes(run(tmp_path, outside))


def test_not_null_after_validated_check_is_the_safe_pattern(tmp_path):
    body = """\
    def upgrade():
        op.execute("SET lock_timeout = '5s'")
        op.execute("ALTER TABLE orders ADD CONSTRAINT ck_x CHECK (x IS NOT NULL) NOT VALID")
        with op.get_context().autocommit_block():
            op.execute("ALTER TABLE orders VALIDATE CONSTRAINT ck_x")
        op.execute("ALTER TABLE orders ALTER COLUMN x SET NOT NULL")
        op.alter_column('orders', 'x', nullable=False)
    """
    assert "M141" not in codes(run(tmp_path, body))
    other = body.replace("ALTER COLUMN x SET", "ALTER COLUMN y SET")
    assert "M141" in codes(run(tmp_path, other))
    unvalidated = body.replace('op.execute("ALTER TABLE orders VALIDATE CONSTRAINT ck_x")', "pass")
    assert "M141" in codes(run(tmp_path, unvalidated))


@pytest.mark.parametrize(
    "column,expected",
    [
        ("sa.Column('t', sa.BigInteger(), sa.Computed('a * 2'))", ["M131"]),
        # a new column without a default is all NULL: PostgreSQL doesn't scan for the FK
        ("sa.Column('u', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True)", []),
        (
            "sa.Column('u', sa.BigInteger(), sa.ForeignKey('users.id'), server_default='1')",
            ["M151"],
        ),
        ("sa.Column('u', sa.Uuid(), server_default=UUID_DEFAULT)", ["M131"]),
    ],
)
def test_add_column_generated_and_inline_fk(tmp_path, column, expected):
    const = "UUID_DEFAULT = sa.text('gen_random_uuid()')\n\n\n"
    body = f"{const}def upgrade():\n{LT}    op.add_column('orders', {column})\n"
    assert codes(run(tmp_path, body)) == expected


@pytest.mark.parametrize(
    "sql,expected",
    [
        ("ALTER TABLE orders ADD COLUMN customer_id bigint REFERENCES users (id)", []),
        ("ALTER TABLE orders ADD COLUMN customer_id bigint DEFAULT 1 REFERENCES users", ["M151"]),
        ("ALTER TABLE orders ADD CONSTRAINT fk FOREIGN KEY (u) REFERENCES users", ["M151"]),
        ("ALTER TABLE refunds ALTER COLUMN type SET DEFAULT 'full'", []),
        ("ALTER TABLE refunds ALTER COLUMN kind TYPE text", ["M140"]),
        ("ALTER TABLE refunds RENAME CONSTRAINT a TO b", []),
    ],
)
def test_sql_alter_details(tmp_path, sql, expected):
    assert codes(run(tmp_path, f"def upgrade():\n{LT}    op.execute({sql!r})\n")) == expected


def test_fk_from_a_small_table_to_a_big_one_needs_lock_timeout(tmp_path):
    sql = "ALTER TABLE users ADD CONSTRAINT fk FOREIGN KEY (o) REFERENCES orders NOT VALID"
    assert codes(run(tmp_path, f"def upgrade():\n    op.execute({sql!r})\n")) == ["M191"]


def core(findings) -> list[str]:
    """codes() without M192 (these bodies skip the idempotency guards on purpose)."""
    return [c for c in codes(findings) if c != "M192"]


# --- lock_timeout per transaction (autocommit_block commits) -----------------------------------

NN_RECIPE = """\
def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE orders ADD CONSTRAINT ck_x CHECK (x IS NOT NULL) NOT VALID")
    with op.get_context().autocommit_block():
        op.execute("ALTER TABLE orders VALIDATE CONSTRAINT ck_x")
{after}
"""


def test_set_local_ends_with_the_autocommit_block(tmp_path):
    tail = '    op.execute("ALTER TABLE orders ALTER COLUMN x SET NOT NULL")'
    f = run(tmp_path, NN_RECIPE.format(after=tail))
    assert core(f) == ["M191"]
    assert [x.line for x in f if x.code == "M191"] == [12]  # the SET NOT NULL, not the first ALTER
    again = "    op.execute(\"SET LOCAL lock_timeout = '5s'\")\n" + tail
    assert core(run(tmp_path, NN_RECIPE.format(after=again))) == []


def test_set_local_inside_an_autocommit_block_does_nothing(tmp_path):
    body = """\
    def upgrade():
        with op.get_context().autocommit_block():
            op.execute("SET LOCAL lock_timeout = '5s'")
            op.execute("ALTER TABLE orders ADD COLUMN y int")
    """
    assert core(run(tmp_path, body)) == ["M191"]
    session = body.replace("SET LOCAL", "SET")
    assert core(run(tmp_path, session)) == []
    for other in (
        "SET SESSION lock_timeout = '5s'",
        "SELECT set_config('lock_timeout', '5s', false)",
    ):
        assert core(run(tmp_path, body.replace("SET LOCAL lock_timeout = '5s'", other))) == []


@pytest.mark.parametrize(
    "steps",
    [
        ["SET lock_timeout = 0"],
        ["SET lock_timeout = '5s'", "RESET lock_timeout"],
        ["SET LOCAL lock_timeout = '5s'", "SET LOCAL lock_timeout TO DEFAULT"],
        ["SET LOCAL lock_timeout = '5s'", "RESET ALL"],
        ["SELECT set_config('lock_timeout', '0', false)"],
        ["SET LOCAL lock_timeout = '0ms'"],
    ],
)
def test_turning_lock_timeout_off_counts(tmp_path, steps):
    sets = "".join(f"    op.execute({s!r})\n" for s in steps)
    body = f"def upgrade():\n{sets}    op.execute('ALTER TABLE orders ADD COLUMN y int')\n"
    assert core(run(tmp_path, body)) == ["M191"]


@pytest.mark.parametrize(
    "sql,expected",
    [
        ("SET lock_timeout TO '5s'", [("session", True)]),
        ("set local lock_timeout='5s'", [("local", True)]),
        ("DO $$ BEGIN EXECUTE 'SET LOCAL lock_timeout = ''5s'''; END $$", [("local", True)]),
        ("SET LOCAL lock_timeout = '0h'", [("local", False)]),
        ("SET lock_timeout = '0.0s'", [("session", False)]),
        ("RESET ALL", [("session", False)]),
    ],
)
def test_lock_timeout_events(sql, expected):
    assert cm.lock_timeout_events(sql) == expected


def test_documented_reset_inside_a_block_then_ddl_after_it(tmp_path):
    body = """\
    def upgrade():
        op.execute("SET LOCAL lock_timeout = '5s'")
        op.execute("ALTER TABLE orders ADD COLUMN y int")
        with op.get_context().autocommit_block():
            op.execute("SET lock_timeout = '5s'")
            op.execute("ALTER TABLE orders ALTER COLUMN y SET DEFAULT 1")
            op.execute("SET lock_timeout = 0")
        op.execute("ALTER TABLE orders ALTER COLUMN y SET DEFAULT 0")
    """
    f = run(tmp_path, body)
    # line 14: the ALTER after the block (the one inside it, line 12, has a plain SET)
    assert core(f) == ["M191"] and [x.line for x in f if x.code == "M191"] == [14]
    again = body.replace(
        '        op.execute("ALTER TABLE orders ALTER COLUMN y SET DEFAULT 0")',
        "        op.execute(\"SET LOCAL lock_timeout = '5s'\")\n"
        '        op.execute("ALTER TABLE orders ALTER COLUMN y SET DEFAULT 0")',
    )
    assert core(run(tmp_path, again)) == []


def test_set_config_local_counts_in_a_transaction(tmp_path):
    body = (
        "def upgrade():\n    op.execute(\"SELECT set_config('lock_timeout', '5s', true)\")\n"
        "    op.add_column('orders', sa.Column('x', sa.Integer()))\n"
    )
    assert core(run(tmp_path, body)) == []


# --- the NOT NULL safe pattern needs the same constraint, validated first ---------------------


@pytest.mark.parametrize(
    "steps,expected",
    [
        # validated, then SET NOT NULL: safe
        (
            [
                "ADD CONSTRAINT ck_x CHECK (x IS NOT NULL) NOT VALID",
                "*VALIDATE CONSTRAINT ck_x",
                "ALTER COLUMN x SET NOT NULL",
            ],
            [],
        ),  # fmt: skip
        # another constraint validated
        (
            [
                "ADD CONSTRAINT ck_x CHECK (x IS NOT NULL) NOT VALID",
                "*VALIDATE CONSTRAINT ck_other",
                "ALTER COLUMN x SET NOT NULL",
            ],
            ["M141"],
        ),  # fmt: skip
        # SET NOT NULL before the VALIDATE
        (
            [
                "ADD CONSTRAINT ck_x CHECK (x IS NOT NULL) NOT VALID, ALTER COLUMN x SET NOT NULL",
                "*VALIDATE CONSTRAINT ck_x",
            ],
            ["M141"],
        ),  # fmt: skip
        # a CHECK validated at once also proves it (M150 for the scan itself)
        (["ADD CONSTRAINT ck_x CHECK (x IS NOT NULL)", "ALTER COLUMN x SET NOT NULL"], ["M150"]),
    ],
)
def test_not_null_safe_pattern_follows_names_and_order(tmp_path, steps, expected):
    lines = [f"def upgrade():\n{LT}"]
    for s in steps:
        if s.startswith("*"):
            lines.append("    with op.get_context().autocommit_block():\n")
            lines.append(f"        op.execute('ALTER TABLE orders {s[1:]}')\n")
            lines.append(LT)
        else:
            lines.append(f"    op.execute('ALTER TABLE orders {s}')\n")
    assert core(run(tmp_path, "".join(lines))) == expected


def test_not_null_safe_pattern_with_ops(tmp_path):
    body = f"""\
def upgrade():
{LT}    op.create_check_constraint('ck_x', 'orders', 'x IS NOT NULL', postgresql_not_valid=True)
    with op.get_context().autocommit_block():
        op.execute('ALTER TABLE orders VALIDATE CONSTRAINT ck_x')
{LT}    op.alter_column('orders', 'x', nullable=False)
"""
    assert core(run(tmp_path, body)) == []
    assert core(run(tmp_path, body.replace("CONSTRAINT ck_x'", "CONSTRAINT ck_y'"))) == ["M141"]


@pytest.mark.parametrize(
    "name,validated,expected",
    [
        # naming convention: "x_not_null" becomes ck_orders_x_not_null
        ("'x_not_null'", "ck_orders_x_not_null", []),
        ("'x_not_null'", "x_not_null", []),
        ("op.f('ck_orders_x_nn')", "ck_orders_x_nn", []),
        ("op.f('x_nn')", "ck_orders_x_nn", ["M141"]),  # op.f: no prefix is added
    ],
)
def test_not_null_safe_pattern_with_the_naming_convention(tmp_path, name, validated, expected):
    body = f"""\
def upgrade():
{LT}    op.create_check_constraint({name}, 'orders', 'x IS NOT NULL', postgresql_not_valid=True)
    with op.get_context().autocommit_block():
        op.execute('ALTER TABLE orders VALIDATE CONSTRAINT {validated}')
{LT}    op.alter_column('orders', 'x', nullable=False)
"""
    assert core(run(tmp_path, body)) == expected


# --- helpers: nested, passed by name, never called --------------------------------------------


def test_nested_helper_runs_where_it_is_called(tmp_path):
    body = """\
    def upgrade():
        conn = op.get_bind()

        def batch(lo, hi):
            conn.execute(sa.text("UPDATE orders SET x = 1 WHERE id >= :lo AND id < :hi"))

        with op.get_context().autocommit_block():
            for lo in range(0, 100, 10):
                batch(lo, lo + 10)
    """
    assert codes(run(tmp_path, body)) == []
    once = body.replace("            for lo in range(0, 100, 10):\n    ", "")
    assert codes(run(tmp_path, once)) == ["M170"]


def test_helper_passed_by_name_is_checked(tmp_path):
    body = """\
    def _a():
        op.create_index('ix', 'orders', ['x'])


    def upgrade():
        for step in (_a,):
            step()
    """
    assert "M120" in codes(run(tmp_path, body))


@pytest.mark.parametrize("depth,expected", [(5, []), (25, ["M172"])])
def test_deep_helper_chains_are_walked_once(tmp_path, depth, expected):
    # each helper calls the next one twice: 2**depth paths. Small: followed in order;
    # huge: still finishes at once, each call checked once, with a warning
    helpers = "".join(f"def _h{i}():\n    _h{i + 1}()\n    _h{i + 1}()\n\n\n" for i in range(depth))
    helpers += f"def _h{depth}():\n    op.add_column('orders', sa.Column('x', sa.Integer()))\n\n\n"
    body = helpers + f"def upgrade():\n{LT}    _h0()\n"
    assert codes(run(tmp_path, body)) == expected


def test_lambda_parameter_does_not_hide_a_constant(tmp_path):
    body = (
        "SQL = 'UPDATE orders SET x = 1'\n\n\ndef upgrade():\n"
        "    key = lambda SQL: SQL\n    op.execute(SQL)\n"
    )
    assert codes(run(tmp_path, body)) == ["M170"]


def test_comprehension_element_counts_as_inside_a_loop(tmp_path):
    body = """\
    def upgrade():
        conn = op.get_bind()
        with op.get_context().autocommit_block():
            [conn.execute(sa.text("UPDATE orders SET x = 1 WHERE id >= :lo"), {"lo": lo})
             for lo in range(0, 100, 10)]
    """
    assert codes(run(tmp_path, body)) == []


@pytest.mark.parametrize(
    "body,expected",
    [
        # only placeholders: unreadable
        (
            "def _run(stmt):\n    op.execute(f'{stmt}')\n\n\ndef upgrade():\n"
            "    _run('UPDATE orders SET x = 1')\n",
            ["M172"],
        ),  # fmt: skip
        ("def upgrade(stmt='x'):\n    op.execute('%s' % stmt)\n", ["M172"]),
        # a variable bound twice: unknown, not the last value
        (
            "def upgrade():\n    sql = 'UPDATE orders SET x = 1'\n    op.execute(sql)\n"
            "    sql = 'SELECT 1'\n    op.execute(sql)\n",
            ["M172", "M172"],
        ),  # fmt: skip
        # known values are resolved: users is small
        (
            "T = 'users'\n\n\ndef upgrade():\n    op.execute('UPDATE {t} SET x = 1'.format(t=T))\n",
            [],
        ),
        ("T = 'users'\n\n\ndef upgrade():\n    op.execute('UPDATE %s SET x = 1' % T)\n", []),
        (
            "T = 'orders'\n\n\ndef upgrade():\n    op.execute('UPDATE %s SET x = 1' % (T,))\n",
            ["M170"],
        ),  # fmt: skip
    ],
)
def test_sql_resolution_edges(tmp_path, body, expected):
    assert codes(run(tmp_path, body)) == expected


@pytest.mark.parametrize(
    "sql,expected",
    [
        (
            "ALTER TABLE orders ADD CONSTRAINT a CHECK (x > 0) NOT VALID, "
            "ADD CONSTRAINT b CHECK (y > 0)",
            ["M150"],
        ),
        (
            "ALTER TABLE orders ADD COLUMN x int, ADD CONSTRAINT c CHECK (x IS NOT NULL) NOT VALID",
            [],
        ),
        ("ALTER TABLE orders ADD CONSTRAINT c CHECK (s IN ('a', 'b')) NOT VALID", []),
        ("ALTER TABLE orders ALTER COLUMN note DROP DEFAULT", []),
        ("ALTER TABLE orders DROP legacy", ["M160"]),
    ],
)
def test_alter_table_actions_are_checked_one_by_one(tmp_path, sql, expected):
    assert codes(run(tmp_path, f"def upgrade():\n{LT}    op.execute({sql!r})\n")) == expected


def test_comments_do_not_count_as_lock_timeout_or_invalid_check(tmp_path):
    body = (
        "def upgrade():\n    # we don't need lock_timeout or indisvalid here\n"
        "    op.add_column('orders', sa.Column('x', sa.Integer()))\n"
        "    with op.get_context().autocommit_block():\n"
        "        op.create_index('ix', 'orders', ['a'], postgresql_concurrently=True,"
        " if_not_exists=True)\n"
    )
    assert sorted(codes(run(tmp_path, body))) == ["M122", "M191", "M192"]
    local = body.replace("    # we", "    op.execute(\"SET LOCAL lock_timeout = '5s'\")\n    # we")
    assert "M191" not in codes(run(tmp_path, local))


@pytest.mark.parametrize(
    "stmt",
    [
        "op.drop_index('ix', table_name='orders')",
        "op.drop_constraint('c', 'orders', type_='check')",
        "op.create_table('notes', sa.Column('o', sa.BigInteger(), sa.ForeignKey('orders.id')))",
    ],
)
def test_more_locking_steps_need_lock_timeout(tmp_path, stmt):
    assert "M191" in codes(run(tmp_path, f"def upgrade():\n    {stmt}\n"))


def test_for_no_key_update_is_not_a_backfill(tmp_path):
    sql = "SELECT id FROM orders FOR NO KEY UPDATE SKIP LOCKED"
    assert codes(run(tmp_path, f"def upgrade():\n    op.execute({sql!r})\n")) == []


def test_every_rule_has_a_hint():
    for code, (level, what, hint) in cm.RULES.items():
        assert level in (cm.ERROR, cm.WARNING) and what and hint, code


# --- the real repository ----------------------------------------------------------------------


def repo_findings(name: str):
    p = next((REPO / cm.VERSIONS).glob(f"{name}_*.py"))
    return cm.check_text(p.read_text(encoding="utf-8"), p)


@pytest.mark.parametrize("name", ["0001", "0002", "0004", "0005", "0006"])
def test_existing_migrations_have_no_errors(name):
    assert [f.code for f in repo_findings(name) if f.level == cm.ERROR] == []


def test_0004_follows_the_safe_pattern_except_lock_timeout():
    assert codes(repo_findings("0004")) == ["M191"]


def test_0003_validated_checks_on_refunds_are_found():
    f = repo_findings("0003")
    assert sorted(codes(f)) == ["M150", "M150", "M191"]
    assert all("refunds" in x.message for x in f if x.code == "M150")


def test_template_migration_is_clean(tmp_path):
    d = tmp_path / "versions"
    d.mkdir()
    (d / "0006_prev.py").write_text(PREV)
    p = d / "0007_template.py"
    shutil.copy(SKILL / "templates" / "add_column_big_table.py", p)
    assert codes(cm.check_text(p.read_text(encoding="utf-8"), p)) == []


# --- command line -----------------------------------------------------------------------------


def test_main_exit_codes_and_json(tmp_path, monkeypatch, capsys):
    run(tmp_path, "def upgrade():\n    op.create_index('ix', 'orders', ['a'])\n")
    p = str(tmp_path / "versions" / "0007_new.py")
    monkeypatch.chdir(tmp_path)
    assert cm.main([p]) == 1
    assert "1 error(s)" in capsys.readouterr().out
    assert cm.main([p, "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data[0]["code"] == "M120" and data[0]["level"] == "error"
    assert cm.main([p, "--small", "orders"]) == 0
    capsys.readouterr()
    run(tmp_path, "def upgrade():\n    op.add_column('orders', sa.Column('x', sa.Integer()))\n")
    assert cm.main([p]) == 0  # warnings only
    assert cm.main([p, "--strict"]) == 1
    assert cm.main(["--list-rules"]) == 0


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_changed_migrations_from_git(tmp_path, monkeypatch, capsys):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    (tmp_path / "alembic.ini").write_text("")
    versions = tmp_path / cm.VERSIONS
    versions.mkdir(parents=True)
    (versions / "0006_prev.py").write_text(PREV + "\n\ndef upgrade():\n    pass\n" + DOWN)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    git("add", ".")
    git("commit", "-qm", "base")
    monkeypatch.chdir(tmp_path)
    assert cm.main([]) == 0
    assert "no changed migrations" in capsys.readouterr().err
    (versions / "0007_ünï.py").write_text(
        HEADER + "def upgrade():\n    op.create_index('ix', 'orders', ['a'])\n" + DOWN
    )
    (tmp_path / "README.md").write_text("not a migration")
    assert cm.main([]) == 1
    out = capsys.readouterr().out
    assert "migrations/versions/0007_ünï.py:8: error M120" in out
    assert "1 file(s)" in out
