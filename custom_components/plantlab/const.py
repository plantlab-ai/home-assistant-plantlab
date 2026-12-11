import json
import uuid
from pathlib import Path

from homeassistant.const import ATTR_ENTITY_ID  # noqa: F401

DOMAIN = "plantlab"

CONF_API_KEY = "api_key"
CONF_HOST = "host"

DEFAULT_HOST = "https://api.plantlab.ai"
DEFAULT_TIMEOUT = 30

INTEGRATION_VERSION = json.loads((Path(__file__).parent / "manifest.json").read_text())["version"]
USER_AGENT = f"PlantLab-HA/{INTEGRATION_VERSION}"

SERVICE_DIAGNOSE = "diagnose"
SERVICE_FEEDBACK = "feedback"

ATTR_IMAGE_PATH = "image_path"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_REQUEST_ID = "request_id"
ATTR_IS_ACCURATE = "is_accurate"
ATTR_PLANT_INDEX = "plant_index"
ATTR_WRONG_PLANT_TYPE = "wrong_plant_type"
ATTR_CORRECT_PLANT_TYPE = "correct_plant_type"
ATTR_WRONG_HEALTH = "wrong_health"
ATTR_CORRECT_HEALTH = "correct_health"
ATTR_WRONG_CONDITION = "wrong_condition"
ATTR_CORRECT_CONDITION = "correct_condition"
ATTR_WRONG_PARTS = "wrong_parts"

CONF_CAMERA_ENTITY = "camera_entity"
CONF_DAILY_TIME = "daily_time"
CONF_FIRST_RUN_NOTIFIED = "first_run_notified"

OPTIONS_URL = "/config/integrations/integration/plantlab"

CONF_CAMERA_SECONDARY = "camera_secondary"
CONF_INTERVAL_MINUTES = "interval_minutes"
CONF_INSTALLATION_ID = "installation_id"
DEFAULT_INTERVAL_MINUTES = 60

CONF_SICK_ENTER = "sick_enter_count"
CONF_SICK_WINDOW = "sick_window_readings"
CONF_SICK_SPAN_HOURS = "sick_span_hours"
CONF_SICK_LEAVE = "sick_leave_count"
CONF_WARN_ENTER_COUNT = "warn_enter_count"
CONF_WARN_ENTER_SHARE = "warn_enter_share"
CONF_WARN_LEAVE_SHARE = "warn_leave_share"
CONF_WARN_WINDOW_HOURS = "warn_window_hours"
CONF_MIN_READINGS = "min_readings_in_window"

ISSUE_INSTALLATION_CAP = "installation_cap_reached"


def new_installation_id() -> str:
    return f"ha-{uuid.uuid4().hex}"
