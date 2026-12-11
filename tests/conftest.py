from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.plantlab.const import CONF_API_KEY, CONF_HOST, DOMAIN

MOCK_API_KEY = "pl_live_test123456789"
MOCK_HOST = "https://api.plantlab.ai"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def _prevent_pycares_thread():
    with patch("pycares._ChannelShutdownManager.start"):
        yield


@pytest.fixture
def mock_config_entry(hass: HomeAssistant):
    entry = MockConfigEntry(
        version=1,
        minor_version=1,
        domain=DOMAIN,
        title="PlantLab",
        data={CONF_API_KEY: MOCK_API_KEY, CONF_HOST: MOCK_HOST},
        source="user",
        unique_id=DOMAIN,
    )
    entry.add_to_hass(hass)
    return entry


HISTORY_RESPONSE = {
    "items": [
        {
            "id": "hist-001",
            "request_id": "req-001",
            "class_id": "healthy",
            "confidence": 0.95,
            "species": "cannabis",
            "is_healthy": True,
            "growth_stage": "flowering",
            "growth_stage_confidence": 0.92,
            "conditions": [],
            "pests": [],
            "engine_version": "1.0.94",
            "created_at": "2026-05-08T10:00:00+00:00",
        },
        {
            "id": "hist-002",
            "request_id": "req-002",
            "class_id": "nitrogen_deficiency",
            "confidence": 0.85,
            "species": "cannabis",
            "is_healthy": False,
            "growth_stage": "vegetative",
            "growth_stage_confidence": 0.89,
            "conditions": [{"class_id": "nitrogen_deficiency", "confidence": 0.85}],
            "pests": [],
            "engine_version": "1.0.94",
            "created_at": "2026-05-08T09:00:00+00:00",
        },
        {
            "id": "hist-003",
            "request_id": "req-003",
            "class_id": "healthy",
            "confidence": 0.91,
            "species": "cannabis",
            "is_healthy": True,
            "growth_stage": "seedling",
            "growth_stage_confidence": 0.88,
            "conditions": [],
            "pests": [],
            "engine_version": "1.0.94",
            "created_at": "2026-05-01T12:00:00+00:00",
        },
    ],
    "count": 3,
    "next_cursor": "",
}


@pytest.fixture
def mock_api_client():
    with patch("custom_components.plantlab.PlantLabApiClient", autospec=True) as mock_cls:
        client = mock_cls.return_value
        client.async_validate = AsyncMock(return_value=True)
        client.async_diagnose = AsyncMock(return_value=DIAGNOSE_RESPONSE_HEALTHY)
        client.async_get_history = AsyncMock(return_value=HISTORY_RESPONSE)
        client.async_get_body_limit = AsyncMock(return_value=None)
        yield client


@pytest.fixture
def mock_api_client_unhealthy(mock_api_client):
    mock_api_client.async_diagnose = AsyncMock(return_value=DIAGNOSE_RESPONSE_UNHEALTHY)
    return mock_api_client


@pytest.fixture
def mock_api_client_out_of_scope(mock_api_client):
    mock_api_client.async_diagnose = AsyncMock(return_value=DIAGNOSE_RESPONSE_OUT_OF_SCOPE)
    return mock_api_client


# Whole-image bbox for single-plant fixtures.
_WHOLE_IMAGE_BBOX = {"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0, "normalized": True}

DIAGNOSE_RESPONSE_HEALTHY = {
    "schema_version": "4.2.0",
    "engine_version": {"api": "1.0.184", "models": "v3"},
    "success": True,
    "species": "cannabis",
    "species_confidence": 0.98,
    "species_name": "Cannabis sativa",
    "in_scope": True,
    "routed_reason": None,
    "subject_index": 0,
    "results": [
        {
            "bbox": _WHOLE_IMAGE_BBOX,
            "is_healthy": True,
            "health_confidence": 0.95,
            "growth_stage": "flowering",
            "growth_stage_confidence": 0.92,
            "conditions": [],
            "pests": [],
            "mulders_hypotheses": [],
            "reliability_score": 0.95,
            "uncertainty_factors": [],
            "environmental_patterns": [],
            "progression_risks": [],
        },
    ],
    "stage_times": {"stage1a": 45.2, "stage1b": 32.1, "stage1c": 18.5, "stage2": 67.3},
}

DIAGNOSE_RESPONSE_UNHEALTHY = {
    "schema_version": "4.2.0",
    "engine_version": {"api": "1.0.184", "models": "v3"},
    "success": True,
    "species": "cannabis",
    "species_confidence": 0.97,
    "species_name": "Cannabis sativa",
    "in_scope": True,
    "routed_reason": None,
    "subject_index": 0,
    "results": [
        {
            "bbox": _WHOLE_IMAGE_BBOX,
            "is_healthy": False,
            "health_confidence": 0.87,
            "growth_stage": "vegetative",
            "growth_stage_confidence": 0.89,
            "conditions": [
                {
                    "class_id": "nitrogen_deficiency",
                    "display_name": "Nitrogen Deficiency",
                    "confidence": 0.85,
                    "coarse_group": "mobile_nutrient",
                },
            ],
            "pests": [
                {
                    "class_id": "spider_mites",
                    "display_name": "Spider Mites",
                    "confidence": 0.72,
                    "coarse_group": "pest",
                },
            ],
            "mulders_hypotheses": [
                {
                    "excess": "potassium_excess",
                    "explains": ["nitrogen_deficiency"],
                    "evidence": 0.85,
                    "evidence_count": 1,
                },
                {
                    "excess": "calcium_excess",
                    "explains": ["nitrogen_deficiency"],
                    "evidence": 0.85,
                    "evidence_count": 1,
                },
            ],
            "reliability_score": 0.82,
            "uncertainty_factors": [],
            "environmental_patterns": [],
            "progression_risks": [],
        },
    ],
    "stage_times": {"stage1a": 40.1, "stage1b": 28.3, "stage1c": 15.7, "stage2": 89.2},
}

DIAGNOSE_RESPONSE_TOMATO_HEALTHY = {
    "schema_version": "4.2.0",
    "engine_version": {"api": "1.0.184", "models": "v3"},
    "success": True,
    "species": "tomato",
    "species_confidence": 0.91,
    "species_name": "Solanum lycopersicum",
    "in_scope": True,
    "routed_reason": None,
    "subject_index": 0,
    "results": [{"bbox": _WHOLE_IMAGE_BBOX, "is_healthy": True, "health_confidence": 0.9}],
}

DIAGNOSE_RESPONSE_TOMATO_UNHEALTHY_NAMED = {
    **DIAGNOSE_RESPONSE_TOMATO_HEALTHY,
    "subject_index": 0,
    "results": [
        {
            "bbox": _WHOLE_IMAGE_BBOX,
            "is_healthy": False,
            "health_confidence": 0.12,
            "conditions": [{"class_id": "early_blight", "display_name": "Early Blight", "confidence": 0.81}],
        }
    ],
}

DIAGNOSE_RESPONSE_TOMATO_UNHEALTHY_UNNAMED = {
    **DIAGNOSE_RESPONSE_TOMATO_HEALTHY,
    "subject_index": 0,
    "results": [{"bbox": _WHOLE_IMAGE_BBOX, "is_healthy": False, "health_confidence": 0.2}],
}

DIAGNOSE_RESPONSE_OUT_OF_SCOPE = {
    "schema_version": "4.2.0",
    "success": True,
    "species": None,
    "species_confidence": None,
    "species_name": None,
    "in_scope": False,
    "routed_reason": "unknown_species",
    "results": [],
}

DIAGNOSE_RESPONSE_SUSPECTED = {
    **DIAGNOSE_RESPONSE_UNHEALTHY,
    "subject_index": 0,
    "results": [
        {
            **DIAGNOSE_RESPONSE_UNHEALTHY["results"][0],
            "conditions": [
                {
                    "class_id": "nitrogen_deficiency",
                    "display_name": "Nitrogen Deficiency",
                    "confidence": 0.31,
                    "coarse_group": "mobile_nutrient",
                    "suspected": True,
                },
                {
                    "class_id": "potassium_deficiency",
                    "display_name": "Potassium Deficiency",
                    "confidence": 0.22,
                    "suspected": True,
                },
            ],
            "pests": [],
        }
    ],
}
