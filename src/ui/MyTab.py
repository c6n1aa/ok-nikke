from ok import Config
from ok.ui.qt.widget.CustomTab import CustomTab
from PySide6.QtCore import QEvent
from qfluentwidgets import BodyLabel, FluentIcon, PrimaryPushButton

from src.tasks.MyOneTimeTask import MyOneTimeTask


# 控件参考 https://github.com/zhiyiYo/PyQt-Fluent-Widgets
class MyTab(CustomTab):
    def __init__(self):
        super().__init__()
        self.logger.info(f'MyTab init {self.__class__.__name__}')
        self.config = Config(self.__class__.__name__, {
            'config1': 0,
            'config2': "test_value"
        })
        self.icon = FluentIcon.FLAG

        self.label = BodyLabel("This is a custom Tab")
        self.add_widget(self.label)

        self.button = PrimaryPushButton("This is a button")
        self.button.clicked.connect(self.button_clicked)
        self.add_widget(self.button)

    @property
    def name(self):
        return "MyTab"

    def button_clicked(self):
        self.logger.info(f'MyTab clicked {self.__class__.__name__}')
        task = self.get_task(MyOneTimeTask)
        if task is not None:
            task.run()
        self.logger.info('MyTab clicked finished')

    def showEvent(self, event):
        super().showEvent(event)
        if event.type() == QEvent.Show:
            self.logger.info(f'MyTab Show {self.__class__.__name__}')


    def hideEvent(self, event: QEvent):
        super().hideEvent(event)
        self.logger.info(f'MyTab hide {self.__class__.__name__}')
