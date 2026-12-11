"""Windows 服务封装：用 pywin32 注册为原生服务，SCM 可正常启停与崩溃重启。

注册（管理员，选项要放在 install 前面）：
    .venv\\Scripts\\python.exe scripts\\windows_service.py --startup=auto install
    sc.exe failure QianchuanConsole reset= 86400 actions= restart/5000/restart/10000/restart/30000
启动/停止：
    sc.exe start QianchuanConsole / sc.exe stop QianchuanConsole
"""
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import servicemanager
import win32event
import win32service
import win32serviceutil

BASE = Path(__file__).resolve().parents[1]
os.chdir(BASE)
sys.path.insert(0, str(BASE))

import logging

LOG_DIR = BASE.parent / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
handler = RotatingFileHandler(
    LOG_DIR / "service.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
)
logging.basicConfig(
    level=logging.INFO,
    handlers=[handler],
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)


class QianchuanService(win32serviceutil.ServiceFramework):
    _svc_name_ = "QianchuanConsole"
    _svc_display_name_ = "Qianchuan Console Backend"
    _svc_description_ = (
        "Qianchuan console backend (FastAPI/uvicorn + Feishu bot + daily budget card)"
    )

    def __init__(self, args):
        super().__init__(args)
        self.hWaitStop = win32event.CreateEvent(None, 0, 0, None)
        self.server = None

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        win32event.SetEvent(self.hWaitStop)
        if self.server is not None:
            self.server.should_exit = True

    def SvcDoRun(self):
        servicemanager.LogInfoMsg("QianchuanConsole starting")
        import uvicorn

        config = uvicorn.Config("app.main:app", host="0.0.0.0", port=8000, log_config=None)
        self.server = uvicorn.Server(config)
        self.server.run()
        servicemanager.LogInfoMsg("QianchuanConsole stopped")


if __name__ == "__main__":
    win32serviceutil.HandleCommandLine(QianchuanService)
