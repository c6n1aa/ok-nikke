from copy import deepcopy

from scripts.prepare_test_images import ROOT, prepare
from src.config import config as app_config

if not (ROOT / "tests" / "images").is_dir():
    prepare()

config = deepcopy(app_config)
config.pop("windows", None)
config["config_folder"] = "dev_tools/test_configs/framework"
