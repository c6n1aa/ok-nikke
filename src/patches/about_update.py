from __future__ import annotations

import os

from ok.util.logger import Logger

from src import update_config
from src.ui.i18n import tr

logger = Logger.get_logger(__name__)

_PENDING_CHANGE = None
_PENDING_CONSUMED = False


def pending_version_change(root: str | None = None):
    global _PENDING_CHANGE, _PENDING_CONSUMED
    if _PENDING_CONSUMED:
        return _PENDING_CHANGE
    _PENDING_CONSUMED = True
    current, previous = update_config.read_versions(root)
    if not current or not previous or current == previous:
        _PENDING_CHANGE = None
        return None
    action = 'update' if update_config.compare(current, previous) > 0 else 'downgrade'
    _PENDING_CHANGE = {'action': action, 'from_version': previous, 'to_version': current}
    try:
        os.remove(os.path.join(root or update_config.package_root(), 'version.txt.prev'))
    except OSError:
        pass
    logger.info(f'pending version change: {_PENDING_CHANGE}')
    return _PENDING_CHANGE


def _notes_locale():
    from ok import og

    locale = getattr(og.app, 'locale', None)
    return locale.name() if locale is not None else 'zh_CN'


def _get_startup_version_change(pyappify_module=None):
    from ok.ui.qt.util.pyappify_startup import StartupVersionChange

    change = pending_version_change()
    if not change:
        return None
    notes = update_config.read_release_notes(change['to_version'], locale=_notes_locale())
    if not notes:
        logger.info(f'no local release notes for {change["to_version"]} (changelog/<tag>.md)')
    return StartupVersionChange(
        title=f'{change["action"].capitalize()} success '
              f'{change["from_version"]} -> {change["to_version"]}',
        content=notes,
        action=change['action'],
        from_version=change['from_version'],
        to_version=change['to_version'],
    )


def _patch_update_card():
    import ok.ui.qt.about.AboutTab as about_tab_module

    from src.ui.UpdateCard import NikkeUpdateCard

    about_tab_module.UpdateCard = NikkeUpdateCard
    logger.info('patched AboutTab.UpdateCard with NikkeUpdateCard')


def _patch_startup_version_change():
    import ok.ui.qt.about.AboutTab as about_tab_module
    import ok.ui.qt.MainWindow as main_window_module

    main_window_module.get_startup_version_change = _get_startup_version_change
    # 关于页用常驻卡片显示同一次版本变动，主窗口仍按原逻辑跳转。
    about_tab_module.get_startup_version_change = lambda pyappify_module: None
    logger.info('patched get_startup_version_change to read version.txt')


def _add_changelog(tab, version):
    from PySide6.QtCore import Qt

    from src.ui.ReleaseNotes import ReleaseNotes

    change = _get_startup_version_change()
    title = tab._startup_version_change_title(change) if change else ''
    tab.changelog = ReleaseNotes(version, _notes_locale(), tab.update_card, change, title)
    card = tab.add_card(tr('更新日志'), tab.changelog)
    # 默认 AlignTop 会将长段落限制在未换行时的建议高度内。
    card.vBoxLayout.setAlignment(Qt.AlignmentFlag(0))
    card.cardLayout.setAlignment(Qt.AlignmentFlag(0))
    tab.vBoxLayout.insertWidget(2 if tab.update_card is not None else 1, card)


KEEP_PROJECT_URLS = (
    'https://github.com/ok-oldking/ok-script',
    'https://github.com/ok-oldking/ok-script-app',
)


def _normalize_project_url(url):
    return str(url or '').strip().rstrip('/').lower()


def _keep_project(url):
    return _normalize_project_url(url) in KEEP_PROJECT_URLS


def _prune_project_cards(tab):
    group = getattr(tab, 'group', None)
    if group is None:
        return None
    from ok.ui.qt.about.ProjectCard import ProjectCard
    from PySide6.QtWidgets import QGridLayout

    grid = group.findChild(QGridLayout)
    if grid is None:
        return None
    kept = []
    for card in group.findChildren(ProjectCard):
        grid.removeWidget(card)
        if _keep_project(card.url):
            kept.append(card)
        else:
            card.setParent(None)
            card.deleteLater()
    for index, card in enumerate(kept):
        grid.addWidget(card, index // 2, index % 2)
    return grid, kept


def _responsive_about(tab, projects):
    from ok.ui.qt.about.LinksBar import LinksBar
    from ok.ui.qt.common.design_system import DesignToken
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from qfluentwidgets import FluentIcon, PushButton, ToolButton

    from src.ui.common import AdaptiveLayout, center_wrapped_text

    project_width = 0
    if projects:
        for card in projects[1]:
            card.hBoxLayout.setAlignment(Qt.AlignmentFlag(0))
            center_wrapped_text(card.vBoxLayout)
            card.contentLabel.setText(card.url.split("/")[-2])
            card.contentLabel.setToolTip(card.url)
            if card.website:
                card.download_button.setText(tr("网站"))
            card.ensurePolished()
            project_width = max(project_width, card.sizeHint().width())
    tab.version_card.contentLabel.setObjectName("versionLabel")
    bar = tab.version_card.findChild(LinksBar)
    download = getattr(bar, "download_button", None)
    if tab.update_card and download:
        download.hide()
    links = {}
    if bar:
        tab.version_card.ensurePolished()
        for button in bar.findChildren(PushButton):
            if button.isHidden():
                continue
            links[button] = (button.text(), button.icon())
            button.setAccessibleName(button.text())
            button.setToolTip(button.text())
            button.setFixedWidth(button.fontMetrics().horizontalAdvance(button.text()) + 52)
    links_width = tab.version_card.minimumSizeHint().width() + 2 * DesignToken.PAGE_MARGIN
    share = getattr(bar, "share_button", None)
    compact_share = None
    if share is not None and share in links:
        compact_share = ToolButton(FluentIcon.SHARE)
        compact_share.setAccessibleName(share.text())
        compact_share.setToolTip(share.text())
        compact_share.clicked.connect(share.click)
        bar.layout.addWidget(compact_share)
    previous = None

    def reflow(width):
        nonlocal previous
        compact = width < max(700, links_width)
        tab.version_card.iconLabel.setVisible(not compact)
        if compact_share is not None and share is not None:
            compact_share.setVisible(compact)
            share.setVisible(not compact)
        for button, (title, icon) in links.items():
            if button is download:
                button.setText("" if compact else title)
                button.setFixedWidth(32 if compact else button.fontMetrics().horizontalAdvance(title) + 52)
                continue
            button.setIcon(QIcon() if compact else icon)
            button.setFixedWidth(button.fontMetrics().horizontalAdvance(title) + (28 if compact else 52))
        if not projects:
            return
        grid, cards = projects
        available = width - 2 * (DesignToken.PAGE_MARGIN + DesignToken.CARD_PADDING)
        for card in cards:
            card.titleLabel.setWordWrap(available < project_width)
        columns = 2 if available >= 2 * project_width + grid.horizontalSpacing() else 1
        if previous == columns:
            return
        previous = columns
        grid.setColumnStretch(1, int(columns == 2))
        for index, card in enumerate(cards):
            grid.removeWidget(card)
            grid.addWidget(card, index // columns, index % columns)

    tab.nikke_layout = AdaptiveLayout(tab, reflow)


def _patch_about_projects():
    import ok.ui.qt.about.AboutTab as about_tab_module

    original_init = about_tab_module.AboutTab.__init__

    def __init__(self, config, pyappify_module=None, exit_event=None):
        if config.get('about'):
            config = {**config, 'about': tr(config['about'])}
        if links := config.get('links'):
            locale = _notes_locale()
            fallback = 'default' if locale.startswith('zh') else 'en_US'
            selected = links.get(locale) or links.get(fallback) or links.get('default')
            config = {**config, 'links': {'default': selected}}
        original_init(self, config, pyappify_module, exit_event)
        projects = _prune_project_cards(self)
        if "version_card" in vars(self):
            if update_config.is_development_build(config.get('version')):
                self.version_card.contentLabel.setText(tr('开发版本'))
            _add_changelog(self, config.get('version'))
            _responsive_about(self, projects)

    about_tab_module.AboutTab.__init__ = __init__
    logger.info('patched AboutTab.__init__ to keep only the ok-script projects')


STARTUP_UPDATE_CHECK_DELAY_MS = 3000


def _patch_update_check_delay():
    import ok.ui.qt.MainWindow as main_window_module

    def update_check_delay_ms():
        return STARTUP_UPDATE_CHECK_DELAY_MS

    main_window_module.update_check_delay_ms = update_check_delay_ms
    logger.info(f'patched update_check_delay_ms to {STARTUP_UPDATE_CHECK_DELAY_MS}ms')


def apply():
    pending_version_change()
    _patch_update_card()
    _patch_startup_version_change()
    _patch_update_check_delay()
    _patch_about_projects()
