"""Ticket triage: runs of tickets and their verdicts, visible only to their organization."""

from alembic import op

revision = "ticket_triage_01"
down_revision = "0001"

TABLES = ("ticket_triage_runs", "ticket_triage_tickets")


def upgrade() -> None:
    op.execute("""
    CREATE TABLE ticket_triage_runs (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        name text NOT NULL,
        tickets int NOT NULL,
        status text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'ready', 'failed')),
        error text,
        ai_status text NOT NULL DEFAULT 'none' CHECK (ai_status IN ('none', 'working', 'ready', 'failed')),
        ai_step int NOT NULL DEFAULT 0,
        ai_error text,
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON ticket_triage_runs (org_id, id DESC);
    CREATE TABLE ticket_triage_tickets (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        run_id uuid NOT NULL REFERENCES ticket_triage_runs ON DELETE CASCADE,
        key text NOT NULL,
        subject text NOT NULL,
        body text NOT NULL,
        labels jsonb NOT NULL,
        urgency text CHECK (urgency IN ('low', 'normal', 'high', 'critical')),
        category text,
        sentiment text,
        score int,
        floor text,
        evidence jsonb,
        unsure boolean NOT NULL DEFAULT false,
        source text,
        notes jsonb,
        priority int NOT NULL DEFAULT 0,
        ai_read boolean NOT NULL DEFAULT false,
        decided text CHECK (decided IN ('low', 'normal', 'high', 'critical')),
        decided_by text,
        UNIQUE (run_id, key)
    );
    CREATE INDEX ON ticket_triage_tickets (org_id, run_id, (-priority), id);
    CREATE INDEX ON ticket_triage_tickets (org_id, run_id, unsure DESC, id) WHERE NOT ai_read;
    """)
    for table in TABLES:
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON {table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
