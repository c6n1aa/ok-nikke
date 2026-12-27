def apply():
    from ok import og
    from ok.ui.qt.tasks.OneTimeTaskTab import OneTimeTaskTab
    from ok.ui.qt.tasks.TaskCard import TaskCard

    from src.tasks.DailyTask import DailyTask

    original_refresh = OneTimeTaskTab.refresh_ui

    def refresh_ui(self):
        if not self.is_standalone or not og.executor.get_task_by_class(DailyTask):
            original_refresh(self)
            return

        from src.ui.TaskBoard import TaskBoard

        for card in self.card_widgets:
            self.remove_task_card(card)
            card.dispose()
            card.deleteLater()
        self.card_widgets.clear()
        self.tasks = [task for task in og.executor.onetime_tasks
                      if getattr(task, "visible", True) and not getattr(task, "group_name", None)]
        if hasattr(self, "board"):
            self.board.reload()
        else:
            self.board = TaskBoard(self)
        state = self.board.state
        for task in self.tasks:
            if task is state.daily or task in state.tasks.values():
                continue
            card = TaskCard(task, True)
            self.card_widgets.append(card)
            self.add_task_card(card)
        self.task_cards_view.setVisible(bool(self.card_widgets))

    OneTimeTaskTab.refresh_ui = refresh_ui
