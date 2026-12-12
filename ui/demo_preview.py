from __future__ import annotations
from pathlib import Path
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QPixmap, QDesktopServices
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QComboBox,QScrollArea
from demos.design_systems import SYSTEMS

class DemoPreview(QWidget):
    def __init__(self,parent=None):
        super().__init__(parent); self.artifact={}; root=QVBoxLayout(self); root.setContentsMargins(0,0,0,0)
        row=QHBoxLayout(); self.mode=QComboBox(); self.mode.addItem('Компьютер · 1440 px','desktop'); self.mode.addItem('Телефон · 390 px','mobile'); self.mode.currentIndexChanged.connect(self.refresh); row.addWidget(self.mode); row.addStretch()
        self.open=QPushButton('Открыть отдельно'); self.open.clicked.connect(self.open_page); row.addWidget(self.open); root.addLayout(row)
        self.meta=QLabel(); self.meta.setWordWrap(True); self.meta.setProperty('muted',True); root.addWidget(self.meta)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); self.image=QLabel('Демо ещё не создано. Соберите его из карточки компании.'); self.image.setAlignment(Qt.AlignmentFlag.AlignCenter); self.image.setWordWrap(True); self.image.setMinimumHeight(260); scroll.setWidget(self.image); root.addWidget(scroll,1)
    def set_artifact(self,artifact):self.artifact=dict(artifact or {}); self.refresh()
    def refresh(self):
        artifact=self.artifact; root=Path(str(artifact.get('output_dir') or Path(str(artifact.get('index_path') or '.')).parent))
        path=root/'preview_mobile.png' if self.mode.currentData()=='mobile' else Path(str(artifact.get('preview_path') or root/'preview.png'))
        pix=QPixmap(str(path)) if path.is_file() else QPixmap()
        if pix.isNull():self.image.setPixmap(QPixmap()); self.image.setText('Предпросмотр не создан. Локальную страницу можно открыть отдельно.' if artifact else 'Демо ещё не создано. Соберите его из карточки компании.')
        else:
            scaled=pix.scaledToWidth(350 if self.mode.currentData()=='mobile' else max(400,self.width()-40),Qt.TransformationMode.SmoothTransformation)
            self.image.setText(''); self.image.setMinimumSize(scaled.size()); self.image.setPixmap(scaled); self.image.setAlignment(Qt.AlignmentFlag.AlignTop|Qt.AlignmentFlag.AlignHCenter)
        key=artifact.get('archetype'); label=SYSTEMS.get(key,(str(key or ''),))[0]
        self.meta.setText((label+' · '+str(artifact.get('created_at') or 'Локальный файл')) if artifact else 'Только подтверждённые данные. Перед публикацией проверьте содержание.')
        self.open.setEnabled(bool(artifact.get('index_path')) and Path(str(artifact['index_path'])).is_file())
    def open_page(self):
        path=Path(str(self.artifact.get('index_path') or '')).resolve()
        if path.is_file() and path.suffix.lower()=='.html':QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'image'):self.refresh()
