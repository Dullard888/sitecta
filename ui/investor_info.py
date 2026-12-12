from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel

class InvestorInfoScreen(QWidget):
    reactivate=Signal()
    def __init__(self,title,parent=None):
        super().__init__(parent)
        root=QVBoxLayout(self); root.setContentsMargins(28,24,28,28)
        head=QLabel(title); head.setProperty('heading',True); root.addWidget(head)
        info=QLabel('Демонстрационный режим\n\nВ этом режиме не показываются ключи, рабочая конфигурация и данные лицензии. Внешние источники, вебхуки и отправка отключены. Компании и показатели вымышлены и хранятся отдельно.\n\nПроверка лицензии при запуске сохраняется. Для обычной работы закройте это окно и запустите RUN_DESKTOP.bat.'); info.setWordWrap(True); info.setMaximumWidth(680); root.addWidget(info); root.addStretch()
    def refresh(self):pass
