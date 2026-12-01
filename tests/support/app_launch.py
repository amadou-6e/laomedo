"""Temporary installed-command resources; no personal state or live provider use."""

from pathlib import Path
import os
import socket
import shutil
import subprocess
import sys
import sysconfig
from tempfile import gettempdir, mkdtemp
import time
from urllib.request import ProxyHandler, Request, build_opener
from urllib.error import URLError
import venv

from laomedo.integrations.langflow.launch.settings import Settings
from support.leases import LeaseServiceProcess
from support.paths import repository_root


class InstalledAppFixture:
    """Own one temporary environment, independent lease and hidden app console."""

    def __init__(self):
        # Explicit cleanup only: a TemporaryDirectory finalizer could remove
        # still-owned resources after an unconfirmed shutdown.
        self.root = Path(mkdtemp(prefix="laomedo-installed-app-"))
        self.environment = self.root / "environment"
        self.python = self.environment / "Scripts/python.exe"
        self.lease = None
        self.process = None
        self.log = None
        self.settings = None
        self.retain_state = False

    def filtered_environment(self):
        allowed = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "TEMP",
            "TMP",
            "DOCKER_CONFIG",
            "DOCKER_CERT_PATH",
        }
        values = {
            key: value for key, value in os.environ.items() if key.upper() in allowed
        }
        values["PIP_CONFIG_FILE"] = os.devnull
        return values

    def prepare(self):
        """Install the exact supplied wheel without downloading or changing globals."""
        wheel = Path(os.environ["LAOMEDO_TEST_APP_WHEEL"])
        if not wheel.is_file():
            raise RuntimeError("test_app_wheel_missing")
        venv.EnvBuilder(with_pip=False).create(self.environment)
        # A nested venv otherwise sees base-Python packages, not this test
        # interpreter's installed optional dependencies. Own-wheel imports take
        # precedence; the checked location below rejects an editable substitution.
        (
            self.environment / "Lib/site-packages/laomedo_test_dependencies.pth"
        ).write_text(
            "import site; site.addsitedir("
            + repr(sysconfig.get_paths()["purelib"])
            + ")\n",
            encoding="utf-8",
        )
        installed = subprocess.run(
            [
                str(self.python),
                "-I",
                "-m",
                "pip",
                "--disable-pip-version-check",
                "install",
                "--no-index",
                "--no-deps",
                "--ignore-installed",
                str(wheel),
            ],
            cwd=self.root,
            env=self.filtered_environment(),
            capture_output=True,
            timeout=120,
        )
        if installed.returncode:
            raise RuntimeError("test_app_wheel_install_failed")
        location = subprocess.run(
            [str(self.python), "-I", "-c", "import laomedo; print(laomedo.__file__)"],
            cwd=self.root,
            env=self.filtered_environment(),
            capture_output=True,
            text=True,
            timeout=30,
        )
        if location.returncode or not Path(location.stdout.strip()).is_relative_to(
            self.environment
        ):
            raise RuntimeError("test_app_installed_package_mismatch")
        self.lease = LeaseServiceProcess()
        self.lease.__enter__()
        frontend = self.root / "frontend"
        frontend.mkdir()
        (frontend / "index.html").write_text(
            "Installed app API fixture", encoding="utf-8"
        )
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        self.settings = Settings(
            private_connections=True,
            frontend=frontend,
            components=repository_root() / "components",
            state=self.root / "profiles",
            activity_db=self.root / "retained-activity.db",
            port=port,
            worker_image=os.environ["LAOMEDO_TEST_GRAPH_WORKER_IMAGE"],
            worker_lease_state=self.lease.state,
        )
        self.origin = f"http://127.0.0.1:{port}"
        (self.root / ".env").write_text(
            "LANGFLOW_SECRET_KEY=synthetic-hostile-key\nLANGFLOW_AUTO_LOGIN=true\n",
            encoding="utf-8",
        )

    def start(self):
        """Start the maintained command outside the checkout; wait without auth."""
        if self.process is not None and self.process.poll() is None:
            raise RuntimeError("test_app_already_running")
        settings = self.settings
        environment = self.filtered_environment()
        environment.update(
            {
                "LANGFLOW_SECRET_KEY": "synthetic-hostile-key",
                "LANGFLOW_AUTO_LOGIN": "true",
                "OPENAI_API_KEY": "synthetic-not-an-account",
                "GH_TOKEN": "synthetic-not-an-account",
                "PYTHONPATH": str(repository_root() / "not-the-installed-package"),
                "HTTP_PROXY": "http://127.0.0.1:1",
            }
        )
        arguments = [
            str(self.python),
            "-I",
            "-m",
            "laomedo.integrations.langflow.launch.cli",
            "--private-connections",
            "--worker-image",
            settings.worker_image,
            "--worker-lease-state",
            str(settings.worker_lease_state),
            "--frontend",
            str(settings.frontend),
            "--components",
            str(settings.components),
            "--state",
            str(settings.state),
            "--activity-db",
            str(settings.activity_db),
            "--port",
            str(settings.port),
        ]
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        self.log = (self.root / "launch.log").open("ab")
        self.process = subprocess.Popen(
            arguments,
            cwd=self.root,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=self.log,
            stderr=self.log,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
            startupinfo=startup,
        )
        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.retain_state = True
                raise RuntimeError(
                    "test_installed_app_start_failed: " + str(self.root / "launch.log")
                )
            try:
                with opener.open(
                    Request(self.origin + "/health"), timeout=1
                ) as response:
                    if response.status == 200:
                        return
            except (URLError, OSError):
                pass
            time.sleep(0.1)
        raise RuntimeError("test_installed_app_start_timeout")

    def stop(self):
        """Signal only the exact test-owned hidden console, never a user's console."""
        process = self.process
        if process is not None and process.poll() is None:
            script = (
                "import ctypes,os,sys,threading; from ctypes import wintypes;"
                "k=ctypes.WinDLL('kernel32',use_last_error=True);"
                "k.FreeConsole();"
                "assert k.AttachConsole(int(sys.argv[1])), 'test_console_attach_failed';"
                "callback=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.DWORD);"
                "received=threading.Event();"
                "handler=callback(lambda event: (received.set(),True)[1]);"
                "k.SetConsoleCtrlHandler.argtypes=[callback,wintypes.BOOL];"
                "assert k.SetConsoleCtrlHandler(handler,True), 'test_console_handler_failed';"
                "assert k.GenerateConsoleCtrlEvent(1,0), 'test_console_signal_failed';"
                # FreeConsole resets handlers; wait for our own delivery before
                # exiting instead of racing that reset against the pending event.
                "assert received.wait(5), 'test_console_delivery_unconfirmed';"
                "os._exit(0)"
            )
            signalled = subprocess.run(
                [sys.executable, "-I", "-c", script, str(process.pid)],
                env=self.filtered_environment(),
                capture_output=True,
                timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if signalled.returncode:
                # This helper sees only a numeric test-owned PID and kernel
                # status, never app output, profile state or credentials.
                raise RuntimeError(
                    f"test_app_signal_failed ({signalled.returncode}): "
                    + signalled.stderr.decode("utf-8", errors="replace")
                )
            try:
                process.wait(timeout=45)
            except subprocess.TimeoutExpired:
                raise RuntimeError("test_app_shutdown_unconfirmed") from None
        if self.log is not None:
            self.log.close()
            self.log = None
        if (self.root / "launch.log").exists() and b"shutdown is unconfirmed" in (
            self.root / "launch.log"
        ).read_bytes():
            raise RuntimeError("test_broker_shutdown_unconfirmed")
        self.process = None

    def close(self):
        """Retain all resources if app shutdown is unconfirmed; never hide cleanup loss."""
        self.stop()
        if self.lease is not None:
            self.lease.__exit__(None, None, None)
            self.lease = None
        if self.retain_state:
            return
        if self.root.resolve().parent != Path(gettempdir()).resolve() or not (
            self.root.name.startswith("laomedo-installed-app-")
        ):
            raise RuntimeError("test_app_cleanup_path_changed")
        shutil.rmtree(self.root)
