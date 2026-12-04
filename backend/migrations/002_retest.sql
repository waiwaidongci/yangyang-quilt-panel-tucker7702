-- Solo-BingwuYear-11: 保温罩复测单、校准单、夹次台账与回执
CREATE TABLE retest_campaigns (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL UNIQUE REFERENCES runs(id),
    created_by uuid NOT NULL REFERENCES users(id),
    state jsonb NOT NULL CHECK (jsonb_typeof(state) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX retest_campaigns_status ON retest_campaigns ((state->>'status'), created_at);

CREATE TABLE retest_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    campaign_id uuid NOT NULL REFERENCES retest_campaigns(id) ON DELETE CASCADE,
    sequence integer NOT NULL,
    kind text NOT NULL CHECK (kind IN ('zeroing','clamp_opened','receipt')),
    details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (campaign_id, sequence)
);
CREATE INDEX retest_events_resource ON retest_events (campaign_id, id DESC);
