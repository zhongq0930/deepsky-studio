"""统一主题（0.5.1）：成对的前景/背景色，显式应用到向导与主窗口。

背景：首启向导在部分 Windows 深色主题下出现“白底白字”，原因是控件依赖继承的
QPalette / 系统主题，而 QWizardPage 自身又用固定底色。这里不再依赖继承：

- 每个窗口都同时设置显式 QPalette 与 QSS（两边颜色成对出现）；
- 浅色/深色主题由当前 palette 的窗口色亮度判定，也可显式指定；
- 输入框、下拉框、列表、按钮、标签全部给出前景/背景与边框色。
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QWidget


@dataclass(frozen=True)
class Theme:
    name: str
    window: str
    window_text: str
    base: str
    text: str
    button: str
    button_text: str
    highlight: str
    highlight_text: str
    border: str
    hint: str


LIGHT = Theme(
    name="light",
    window="#f6f7f9", window_text="#1b1f24",
    base="#ffffff", text="#1b1f24",
    button="#e9edf2", button_text="#1b1f24",
    highlight="#0b5cad", highlight_text="#ffffff",
    border="#9aa4b2", hint="#4a5563",
)

DARK = Theme(
    name="dark",
    window="#1e1f22", window_text="#eceff4",
    base="#26282c", text="#eceff4",
    button="#33363b", button_text="#eceff4",
    highlight="#7fb2ff", highlight_text="#10131a",
    border="#4b5058", hint="#b9c2cc",
)


def relative_luminance(color: QColor) -> float:
    """WCAG 相对亮度（0 黑 → 1 白）。"""
    def channel(value: int) -> float:
        c = value / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = channel(color.red()), channel(color.green()), channel(color.blue())
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(foreground: QColor, background: QColor) -> float:
    """WCAG 对比度：(亮 + 0.05) / (暗 + 0.05)。"""
    a = relative_luminance(foreground)
    b = relative_luminance(background)
    high, low = max(a, b), min(a, b)
    return (high + 0.05) / (low + 0.05)


def is_dark_palette(palette: QPalette) -> bool:
    return relative_luminance(palette.color(QPalette.ColorRole.Window)) < 0.5


def theme_for(widget: QWidget, override: Theme | None = None) -> Theme:
    if override is not None:
        return override
    return DARK if is_dark_palette(widget.palette()) else LIGHT


def build_palette(theme: Theme) -> QPalette:
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: theme.window,
        QPalette.ColorRole.WindowText: theme.window_text,
        QPalette.ColorRole.Base: theme.base,
        QPalette.ColorRole.Text: theme.text,
        QPalette.ColorRole.Button: theme.button,
        QPalette.ColorRole.ButtonText: theme.button_text,
        QPalette.ColorRole.Highlight: theme.highlight,
        QPalette.ColorRole.HighlightedText: theme.highlight_text,
        QPalette.ColorRole.ToolTipBase: theme.base,
        QPalette.ColorRole.ToolTipText: theme.text,
        QPalette.ColorRole.PlaceholderText: theme.hint,
    }
    for role, value in roles.items():
        palette.setColor(role, QColor(value))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText,
                     QColor(theme.hint))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text,
                     QColor(theme.hint))
    return palette


def stylesheet(theme: Theme) -> str:
    return f"""
QWizard, QWizardPage, QMainWindow, QDialog {{
    background-color: {theme.window};
    color: {theme.window_text};
}}
QWizardPage QLabel, QLabel {{
    background-color: {theme.window};
    color: {theme.window_text};
}}
QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background-color: {theme.base};
    color: {theme.text};
    border: 1px solid {theme.border};
    border-radius: 4px;
    padding: 3px 6px;
    selection-background-color: {theme.highlight};
    selection-color: {theme.highlight_text};
}}
QLineEdit:disabled, QDoubleSpinBox:disabled, QSpinBox:disabled,
QComboBox:disabled {{
    background-color: {theme.button};
    color: {theme.hint};
}}
QComboBox QAbstractItemView {{
    background-color: {theme.base};
    color: {theme.text};
    selection-background-color: {theme.highlight};
    selection-color: {theme.highlight_text};
}}
QCheckBox, QRadioButton, QGroupBox {{
    color: {theme.window_text};
    background-color: {theme.window};
}}
QGroupBox {{
    border: 1px solid {theme.border};
    border-radius: 6px;
    margin-top: 10px;
    padding-top: 6px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 4px;
    color: {theme.window_text};
}}
QListWidget, QTableWidget, QTreeWidget, QTableView {{
    background-color: {theme.base};
    alternate-background-color: {theme.button};
    color: {theme.text};
    border: 1px solid {theme.border};
    selection-background-color: {theme.highlight};
    selection-color: {theme.highlight_text};
}}
QHeaderView::section {{
    background-color: {theme.button};
    color: {theme.button_text};
    border: 1px solid {theme.border};
    padding: 4px;
}}
QPushButton {{
    background-color: {theme.button};
    color: {theme.button_text};
    border: 1px solid {theme.border};
    border-radius: 4px;
    padding: 5px 12px;
}}
QPushButton:hover {{
    border-color: {theme.highlight};
}}
QPushButton:disabled {{
    color: {theme.hint};
}}
QMessageBox, QFileDialog {{
    background-color: {theme.window};
    color: {theme.window_text};
}}
"""


def apply_theme(widget: QWidget, override: Theme | None = None) -> Theme:
    """显式给控件设置 palette + QSS；子控件随 palette 继承成对颜色。"""
    theme = theme_for(widget, override)
    widget.setPalette(build_palette(theme))
    widget.setStyleSheet(stylesheet(theme))
    widget.setAutoFillBackground(True)
    return theme


def apply_palette_recursive(widget: QWidget, palette: QPalette | None = None) -> None:
    """把 palette 逐个下发给所有子控件。

    不同平台的 QWizard / QWizardPage 会在 show 时重置部分子控件 palette，
    只依赖继承会出现“页面是浅色、文字仍是白色”。这里显式覆盖每一个子控件。
    """
    target = palette or widget.palette()
    widget.setPalette(target)
    for child in widget.findChildren(QWidget):
        child.setPalette(target)
