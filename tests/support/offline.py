"""供 TaskTestCase 加载静态截图，不初始化实机窗口或读写用户任务配置。"""

from copy import deepcopy

from scripts.prepare_test_images import ROOT, prepare
from src.config import config as app_config

# 在新克隆中直接运行单个截图测试时也能离线准备数据。
if not (ROOT / "tests" / "images").is_dir():
    prepare()

config = deepcopy(app_config)
config.pop("windows", None)
config["config_folder"] = "dev_tools/test_configs/framework"
