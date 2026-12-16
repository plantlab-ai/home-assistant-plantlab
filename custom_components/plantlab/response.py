def detected_species(data: dict | None) -> str | None:
    if not data or not data.get("in_scope"):
        return None
    return data.get("species")


def species_confidence(data: dict | None) -> float | None:
    if detected_species(data) is None:
        return None
    return data.get("species_confidence")


def primary_plant(data: dict | None) -> dict:
    """The subject plant of a diagnose response, or an empty dict when it has none.

    Schema 5.0.0 names the subject in ``subject_index``. For a two-view request
    it is the combined plant of both views. A response with no valid
    ``subject_index`` (an out-of-scope image, or only skipped plant boxes) has
    no subject."""
    if not data:
        return {}
    results = data.get("results")
    index = data.get("subject_index")
    if not results or not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(results):
        return {}
    return results[index]


def has_diagnosis(data: dict) -> bool:
    return bool(primary_plant(data))


def prediction_name(prediction: dict) -> str:
    return prediction.get("display_name", prediction.get("class_id", "unknown"))


def is_suspected(prediction: dict) -> bool:
    return prediction.get("suspected") is True


def prediction_state(predictions: list[dict]) -> str:
    if not predictions:
        return "none"
    top = predictions[0]
    name = prediction_name(top)
    return f"Suspected: {name}" if is_suspected(top) else name


_NOTE_TEXT = {
    "healthy_low_confidence": "Healthy, low confidence, look again.",
    "color_cast": (
        "Colored light hides the leaf color in this photo, so the result is less reliable. "
        "Take a photo under white light."
    ),
}


def photo_notes(plant: dict) -> list[str]:
    return [_NOTE_TEXT[factor] for factor in plant.get("uncertainty_factors") or [] if factor in _NOTE_TEXT]
