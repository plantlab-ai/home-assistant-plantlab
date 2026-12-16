# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.14.0] - 2026-12-16

### Added

- The Health sensor has a `notes` attribute with plain words for the two notes that PlantLab can add to a photo: "Healthy, low confidence, look again." and a note that colored light hides leaf color and a photo under white light is needed. The `uncertainty_factors` attribute of the Reliability sensor carries the ids `healthy_low_confidence` and `color_cast` unchanged.

## [0.13.0] - 2026-12-11

### Added

- Smoothing for a camera that diagnoses all day. Four new sensors per camera stream: `Smoothed health` (healthy, warning or sick), `Smoothed condition`, `Sick readings (24h)` and `Sick readings (7d)`. The state reads the last 7 days of the stream's PlantLab history. Sick starts when 4 of the last 6 readings within 48 hours are sick, and ends when at most 1 of the 6 is sick. A warning starts when at least 3 readings in 24 hours are sick and they are at least a third of the readings, and ends below 3 or below a quarter. Too few readings in 24 hours keep the last state and mark it stale. All numbers are options under "Smoothing". Smoothing needs a PlantLab plan with history. On a free plan, the smoothed health sensor says so.
- A stable PlantLab installation ID for each camera stream. The integration sends it with every diagnosis (action, button and schedule) and every history read, only when the account has history. A second stream under the same account is a second PlantLab entry. When the plan has no free installation left, Home Assistant shows a repair issue.
- An optional second camera per stream. Both photos go to PlantLab in one request and count as one diagnosis. The `plantlab.diagnose` action takes `entity_id_secondary`, `image_path_secondary` and `config_entry_id`. An action call for the camera of a stream, or with `config_entry_id`, belongs to that stream and sends its second camera by default. Any other call is a single diagnosis outside every stream and sends no installation ID.
- An interval schedule per stream (in minutes, 60 suggested for a new stream) beside the daily time.
- The Problem and Health sensors read response schema 5.0.0: the subject plant is `results[subject_index]`, and the health sensor shows `verdict` and `views_scored`.

### Changed

- A response with no subject plant (only skipped plant boxes) leaves Health, Conditions, Pests and the other plant sensors unknown. Before, they read the first plant box.
- A diagnosis for either camera of a pair captures the pair in the configured order. A reload during a capture or a request drops the photos or the response, and no sensor of the new entry shows it.
- The history of a stream is smoothed off the event loop, and a warning that ended between two readings stays ended.
- PlantLab accepts a fixed size for a whole request. The integration reads that size from PlantLab (32 MB if it cannot). A photo that does not fit its share of the request (the whole budget for one camera, an equal part for two) is saved again as a smaller JPEG, turned upright by its camera orientation tag, before it is sent. A photo that fits is sent unchanged. Before, a photo over the limit made PlantLab answer with an error, shown as a connection error.
- Every PlantLab entry updates only its own sensors. Before, a diagnosis updated the sensors of all entries.
- The diagnosis activity counts include only history rows that carry a health verdict.
- The log line of a failed schedule run says "Scheduled" instead of "Daily".

## [0.12.0] - 2026-12-04

### Added

- A `plantlab.feedback` action. It tells PlantLab whether a diagnosis was right. After a wrong verdict, you mark the plant type, the healthy or sick call, or the condition for each plant, with an optional right answer or `not_sure`. Without `request_id`, it uses the last diagnosis of the chosen entry. PlantLab refusals show as clear errors.

### Changed

- When PlantLab answers that it is busy (503 `SERVER_BUSY`), the integration waits the time the server asks for (5 seconds if it does not say, at most 30) and tries again, up to 3 tries in all. A busy answer does not count against your limit. After the last try, Home Assistant shows a "PlantLab is busy" error. The button, the daily diagnosis and the action all use this.

## [0.11.0] - 2026-11-27

### Added

- A Diagnose button entity that diagnoses the camera chosen in the integration options.
- Integration options to pick a camera and a time for one automatic diagnosis a day. The daily diagnosis runs only when both are set.
- A notification after the first setup that links to these options and explains what to do without a camera.

### Fixed

- `plantlab.diagnose` now refuses an `image_path` outside the folders Home Assistant allows (`allowlist_external_dirs` and `media_dirs`). Examples and the first-run notification use `/media`, because Home Assistant serves `/config/www` publicly without a login.

## [0.10.4] - 2026-11-04

### Changed

- Stop polling `/history` after a tier denial, instead of checking again every 24 hours. A reload checks again.

## [0.10.3] - 2026-10-28

### Changed

- Align diagnosis fixtures and the client contract with API schema 4.2.0, which removes third-party verification.

## [0.10.2] - 2026-10-19

### Fixed

- An invalid key on the history endpoint now starts Home Assistant reauthentication. The flow validates a replacement key, keeps the configured host, and updates the existing entry.
- When history access returns 403, the integration retries after 24 hours. A successful history response restores the 30-minute poll interval.

## [0.10.1] - 2026-10-12

### Changed

- Every request to the PlantLab API sends `User-Agent: PlantLab-HA/<version>`, so the server logs show which integration release made a call.
- A 429 from `plantlab.diagnose` reads the API's `code`, `limit` and `retryAfter`. The error now says whether the daily limit, the monthly limit, or a short rate limit applied, and when to try again. It no longer always claims the free tier allows 3 diagnoses a day.

## [0.10.0] - 2026-10-08

### Changed

- Tomato diagnoses are shown like cannabis diagnoses: health, conditions, pests, and the problem sensor. An unhealthy tomato can have no named cause.
- The integration reads only the current PlantLab response shape (schema 4.1.0). Health attributes add `species_name`.

### Removed

- Legacy `is_cannabis` and `cannabis_confidence` support, the schema 3.x and 4.0.0 fallbacks, and the `tomato_detected` and `not_cannabis` health states.

## [0.9.1] - 2026-10-06

### Added

- Read the per-item `suspected` flag from the API. When the plant is unhealthy and no condition passes its threshold, the API (v1.0.180) returns its best candidates flagged `suspected`. They no longer look like confident detections.
- The conditions and pests sensors show `Suspected: <name>` when the top item is suspected. Both sensors, and the problem binary sensor, expose a `suspected` attribute. Each listed condition, pest, and problem carries its own `suspected` flag. English and German translations are included.

### Fixed

- The README example automation read `is_healthy` and `conditions` from the top level of the response. Since schema 3.0.0 they sit in `results[0]`. The example now reads `results[0]` and says when the conditions are only suspected.

## [0.9.0] - 2026-10-05

### Added

- Add `sensor.plantlab_species` for cannabis, tomato, or unknown species. It also reports the species score and routing fields.
- Read the PlantLab API schema 4.0.0 response while keeping support for schema 3.1.0.

### Changed

- The health sensor reports `tomato_detected` without a health verdict and `out_of_scope` for a schema 4.0.0 reject. A legacy reject keeps `not_cannabis`.
- Health attributes use `species`, `species_confidence`, `in_scope`, and `routed_reason` instead of the cannabis yes/no attributes.
- Tomato and unknown species do not show condition, pest, nutrient, or problem verdicts. Tomato plant count stays unknown because the API does not count tomato plants.
- History activity counts health results for cannabis only, including older history rows.

### Fixed

- The `problem` binary sensor no longer fires for images that are not cannabis. Stage 1A rejects the image before health is ever assessed, but the API sent `is_healthy: false` on that exit (fixed API-side in v1.0.167), so `not is_healthy` reported "problem detected" for a photo of a pot, a lamp or a coffee mug. The sensor now checks `is_cannabis` first and reports unknown, and keeps doing so against an older API.
- `sensor.plantlab_plant_count` reported `1` for a non-cannabis image. The API wraps even a Stage-1A rejection as one whole-frame result entry, so counting `results[]` counted a plant that was never detected. Now `0` when `is_cannabis` is false.
- The 24-hour history stats counted every non-cannabis diagnosis as **unhealthy**. `/history` reports `is_healthy` as a plain bool, so those entries read `false`; they are now excluded from the healthy/unhealthy split while still counting toward the total.

### Changed

- The `DIAGNOSE_RESPONSE_NOT_CANNABIS` test fixture used `"results": []`, which the API never sends -- it always returns at least one entry. Corrected to the real wire shape, which is what exposed the plant-count bug. A legacy fixture carrying the pre-v1.0.167 `is_healthy: false` is kept so the guards stay honest against an older API.

## [0.8.0] - 2026-07-22

### Added

- New sensor `sensor.plantlab_likely_area` surfaces the PlantLab API schema 3.1.0 `coarse_fallback` field: when the specific (fine-class) diagnosis is below the API's confidence threshold, the response carries the clinical coarse group (mobile-nutrient, new-growth nutrient, watering/root-zone, light/heat, fungal/viral disease, or pest) instead of asserting an uncertain specific label. State is the group key, or `none` when the API was confident. Lets automations react when the diagnosis is only reliable at the group level. German translation included (`Wahrscheinlicher Bereich`).
- The `conditions` and `pests` sensors now expose a per-item `coarse_group` in their attribute lists (schema 3.1.0), so each detected condition/pest can be hedged to its clinical group.

### Changed

- Test fixtures updated to schema 3.1.0. The additions are non-breaking: an older API that omits `coarse_group`/`coarse_fallback` yields null/`none`, so the integration keeps working against an as-yet-unupgraded server.

## [0.7.0] - 2026-06-29

### Changed

- Migrated to PlantLab API schema 3.0.0. The diagnose response is now per-plant: health, growth stage, conditions, pests, nutrient (Mulder's) analysis, reliability and uncertainty fields moved out of the top level into a `results[]` array, one entry per detected plant (each carrying a normalized `bbox`). Image-level fields (`is_cannabis`, `cannabis_confidence`, `engine_version`) stay at the top level. The existing sensors now surface the **primary (first) plant** via `results[0]`; behavior for the common single-plant photo is unchanged.
- The integration tolerates a pre-3.0.0 (flat) response during a staged rollout: when a payload has no `results` key, the per-plant sensors fall back to reading the top-level fields, so an updated integration keeps working against an as-yet-unupgraded API.

### Added

- New diagnostic sensor `sensor.plantlab_plant_count` reports the number of plants the last diagnosis detected (`len(results)`; `0` for a not-cannabis image). Lets automations notice when a frame held more than one plant — only the primary plant is broken out across the other sensors. German translation included (`Anzahl Pflanzen`).

## [0.6.0] - 2026-05-08

### Added

- New diagnostic sensor `sensor.plantlab_history_activity` polls `GET /history` every 30 minutes and exposes diagnosis activity metrics: count of diagnoses in the last 24 hours (state), healthy/unhealthy split for 24h, total 7-day count, most-recent diagnosis timestamp, and a `tier_unavailable` flag when the endpoint returns 403 (free tier or training opt-in disabled). On 403 the sensor reports state `0` with `tier_unavailable=true` — no error state or log spam.
- New `async_get_history` method on `PlantLabApiClient` with a 5-second timeout and `PlantLabTierError` for 403 responses.
- `HistoryCoordinator` (`coordinator.py`) — separate `DataUpdateCoordinator` with a 30-minute polling interval, retry-once semantics on transient failures (leaves previous state on `UpdateFailed`), and a one-shot info log for the tier-unavailable case.
- German translation for the new sensor (`Diagnoseaktivität`).

## [0.5.0] - 2026-05-07

### Added

- New diagnostic sensor `sensor.plantlab_engine_version` exposes the API build that served the last diagnosis (state) and the global model iteration label as a `models` attribute. Lets automations detect when PlantLab ships a new engine and react (e.g. invalidate caches, recompute thresholds, log the transition). Surfaces the `engine_version` block introduced by API schema 2.1.0.

### Changed

- Bumped supported PlantLab API schema to 2.1.0 (additive: new optional `engine_version` field). Older API responses without the field continue to work; the new sensor reports `unknown`.
- German translation added for the new sensor (`Engine-Version` / `Modelle`).

## [0.4.0] - 2026-04-29

### Changed

- Migrated to PlantLab API schema 2.0.0. The integration now consumes `reliability_score` (Stage 2 output, optional 0-1 float) in place of the removed `diagnostic_confidence` and `safety_classification` fields.
- Renamed `sensor.plantlab_diagnostic_confidence` to `sensor.plantlab_reliability_score`. The percentage state behaves as before (0-100%), and a derived `reliability_label` attribute (`confident` >= 70%, `uncertain` >= 30%, otherwise `low_confidence`) replaces the previous `safety_classification` attribute.
- Conditions and Pests sensor `confidence` attribute renamed to `reliability_score` for consistency with the new schema.

### Breaking

- Entity ID change: `sensor.plantlab_diagnostic_confidence` no longer exists. Users with dashboards or automations referencing the old entity must update them to `sensor.plantlab_reliability_score`. Removing and re-adding the integration is the cleanest path; otherwise the old entity will linger as unavailable in the entity registry.
- The `safety_classification` attribute is gone. Automations reading it should switch to either the numeric state of `sensor.plantlab_reliability_score` or the new `reliability_label` attribute.
- When the API response omits `reliability_score` (for example, against a 1.x server, or when Stage 2 did not run), the sensor reports `unknown` rather than crashing.

## [0.3.1] - 2026-04-16

### Fixed

- Formatted `tests/test_translations.py` to satisfy Ruff format checks and restore passing CI for the translation test additions released in `v0.3.0`.

## [0.3.0] - 2026-04-16

### Added

- Promoted `severity`, `treatment_steps`, and inline `confidence` attributes on the Conditions and Pests sensors for cleaner Home Assistant card rendering.
- German (`de`) translations for entity names, states, attributes, and config flow copy, alongside complete English translation catalogs.
- Translation integrity and fallback tests covering German loading, English fallback for unsupported or incomplete languages, and required translation key coverage.

## [0.2.0] - 2026-04-15

### Added

- `sensor.plantlab_diagnostic_confidence` — overall diagnosis confidence as a percentage (0-100%). Attributes include `safety_classification` and `uncertainty_factors` for automation use.

## [0.1.1] - 2026-03-26

### Added

- `sensor.plantlab_nutrient_analysis` — surfaces Mulders Chart antagonism analysis from the API, showing the most likely excess nutrient causing detected deficiencies (state: top hypothesis, attributes: full ranked list)

## [0.1.0] - 2026-03-26

### Added

- Config flow with API key validation via `/info` endpoint
- `plantlab.diagnose` service action accepting camera entity or image file path
- Response data returned via `response_variable` for automation chains
- Sensor entities: health, conditions, pests, growth stage
- Binary sensor: problem detection (on when unhealthy)
- Dispatcher-based sensor updates (event-driven, no polling)
- Rate limit handling for free tier (3 diagnoses/day)
- HACS compatibility
