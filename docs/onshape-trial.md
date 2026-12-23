# Onshape trial, 2026-12-23

Run with `tools/onshape_trial.py` against a private document. The test plate was 51 × 28 × 1.6 mm with a 3 mm hole, then replaced by a 60 mm long version.

| Question | Result |
|---|---|
| Upload | Works. The reply's `id` is the file element and `translationId` is the conversion |
| Part Studio id | First entry of `resultElementIds` once `requestState` is `DONE` |
| Replacement | Updated the same file element and the same Part Studio. No extra tabs |
| Size in Onshape | 51 × 28 × 1.6 mm before, 60 × 28 × 1.6 mm after |
| Body, face and edge ids | All identical after the replacement |
| API calls | 3 for each upload or replacement of this small plate; slower conversions use more |

Not tested: an enclosure that references the plate. Unchanged ids suggest references survive a size change. A new model with different faces or holes may get different ids and break them.
