SELECT COUNT(*) AS in_window FROM events
WHERE recorded_at >= 1735689600 AND recorded_at < 1735776000;
