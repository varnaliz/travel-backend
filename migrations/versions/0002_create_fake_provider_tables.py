"""Create the fake providers' own tables, in a separate schema that the app never reads."""

from alembic import op

revision = "0002"
down_revision = "0001"

CREATE_STATEMENTS = [
    "CREATE SCHEMA fakes",
    # Always exactly one row.
    """
    CREATE TABLE fakes.settings (
        only_row  boolean PRIMARY KEY DEFAULT true CHECK (only_row),
        payment   text NOT NULL DEFAULT 'ok'
                  CHECK (payment IN ('ok', 'slow', 'decline', 'charge_then_timeout')),
        ai        text NOT NULL DEFAULT 'ok'
                  CHECK (ai IN ('ok', 'slow', 'error', 'malformed'))
    )
    """,
    "INSERT INTO fakes.settings DEFAULT VALUES",
    # No unique constraint on reference: if the app ever charged twice, we want to see it.
    """
    CREATE TABLE fakes.payment_charges (
        id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        reference    text NOT NULL,
        amount_fils  bigint NOT NULL,
        status       text NOT NULL CHECK (status IN ('succeeded', 'declined')),
        created_at   timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX payment_charges_by_reference ON fakes.payment_charges (reference)",
    """
    CREATE TABLE fakes.ai_calls (
        id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        reference   text NOT NULL,
        mode        text NOT NULL,
        created_at  timestamptz NOT NULL DEFAULT now()
    )
    """,
]


def upgrade():
    for statement in CREATE_STATEMENTS:
        op.execute(statement)


def downgrade():
    op.execute("DROP SCHEMA fakes CASCADE")
