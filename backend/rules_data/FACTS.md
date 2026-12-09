# Fact vocabulary (shared by rules, the understanding layer, and the UI)

All facts are categorical ranges. No personal data, no exact numbers.
`unknown` (or a missing key) always means "the user does not know / did not say".

| fact | allowed values | notes |
|---|---|---|
| activity_type | workshop, retail, services, manufacturing, trade, professional, agriculture, other, unknown | extend with the researcher |
| annual_revenue_range | below_threshold, above_threshold, unknown | threshold is defined per rule from the official text |
| business_start_period | before_2024, 2024, 2025, 2026, unknown | |
| registration_status | registered, unregistered, registered_late, unknown | |
| legal_form | sole_proprietor, partnership, company, unknown | |
| has_pending_dispute | true, false, unknown | |

Rules whose `id` starts with `SAMPLE-` are test fixtures with placeholder values and are not law.
Real rules use `_TEMPLATE.json` and must be filled from the official text and reviewed.
