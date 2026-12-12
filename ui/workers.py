from __future__ import annotations

import asyncio
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

_ACTIVE_WORKERS: set[QRunnable] = set()


class WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(str)
    finished = Signal()


class FunctionWorker(QRunnable):
    def __init__(self, fn: Callable[..., Any], *args, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            result = self.fn(*self.args, **self.kwargs)
            self.signals.result.emit(result)
        except Exception as exc:
            self.signals.error.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.signals.finished.emit()


class AsyncWorker(QRunnable):
    def __init__(self, coro_factory: Callable[..., Any], *args, **kwargs):
        super().__init__()
        self.coro_factory = coro_factory
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            result = asyncio.run(self.coro_factory(*self.args, **self.kwargs))
            self.signals.result.emit(result)
        except Exception as exc:
            self.signals.error.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.signals.finished.emit()


def _start_worker(worker: QRunnable, *, on_finished=None):
    # Keep both the Python wrapper and the C++ QRunnable alive until the queued
    # finished signal is handled on the GUI thread.  Losing a QRunnable wrapper
    # while Qt is still dispatching its signals can turn a harmless GC race into
    # a native Windows access violation.
    worker.setAutoDelete(False)
    _ACTIVE_WORKERS.add(worker)

    def _cleanup():
        try:
            if on_finished:
                on_finished()
        finally:
            _ACTIVE_WORKERS.discard(worker)
            try:
                worker.signals.finished.disconnect(_cleanup)
            except Exception:
                pass

    worker.signals.finished.connect(_cleanup)
    QThreadPool.globalInstance().start(worker)
    return worker


def run_function(fn: Callable[..., Any], *args, on_result=None, on_error=None, on_finished=None, **kwargs):
    worker = FunctionWorker(fn, *args, **kwargs)
    if on_result: worker.signals.result.connect(on_result)
    if on_error: worker.signals.error.connect(on_error)
    return _start_worker(worker, on_finished=on_finished)


def run_async(coro_factory: Callable[..., Any], *args, on_result=None, on_error=None, on_finished=None, **kwargs):
    worker = AsyncWorker(coro_factory, *args, **kwargs)
    if on_result: worker.signals.result.connect(on_result)
    if on_error: worker.signals.error.connect(on_error)
    return _start_worker(worker, on_finished=on_finished)
