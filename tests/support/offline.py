"""供 TaskTestCase 加载静态截图，不初始化实机窗口或读写用户任务配置。"""

from copy import deepcopy

from src.config import config as app_config

config = deepcopy(app_config)
config.pop("windows", None)
config["config_folder"] = "dev_tools/test_configs/framework"
