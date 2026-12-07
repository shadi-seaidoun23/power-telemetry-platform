-- Anomalies found by the detector (ticket 09) in the 1-minute rollups.
-- Named after the ticket so it can't collide with other branches' migrations; depends on 0001.
CREATE TABLE anomalies (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    node_id          uuid NOT NULL REFERENCES nodes (id),
    metric_id        integer NOT NULL REFERENCES metrics (id),
    -- [starts_at, ends_at): from the first flagged 1-minute bucket to the end of the last one.
    starts_at        timestamptz NOT NULL,
    -- NULL while the Anomaly is still going on (its last bucket is the latest one examined).
    ends_at          timestamptz CHECK (ends_at > starts_at),
    peak_z           double precision NOT NULL,
    peak_value       double precision NOT NULL,
    -- The rolling baseline the Anomaly departed from; z = (value - mean) / std.
    baseline_mean    double precision NOT NULL,
    baseline_std     double precision NOT NULL CHECK (baseline_std > 0),
    -- Algorithm and settings that found it, so runs of different detectors can be compared.
    detector_version text NOT NULL,
    detected_at      timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    -- Running the detector again over the same data updates the row instead of adding one.
    UNIQUE (node_id, metric_id, detector_version, starts_at)
);
CREATE INDEX anomalies_starts_at_idx ON anomalies (starts_at);
