"""Fresh authenticated local services with real gateways and synthetic GitHub replies."""

from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from laomedo.github.interface.issues.server import IssueServer
from laomedo.github.interface.pull_requests.server import PullRequestServer


class HostServiceFixture:
    """Own sockets, durable grant stores, synthetic credentials and environment bindings."""

    def __init__(self):
        self.temporary = TemporaryDirectory(prefix="laomedo-host-github-")
        self.root = Path(self.temporary.name)
        self.bindings = ExitStack()
        self.cases, self.services, self.threads = {}, [], []

    @staticmethod
    def create_case(kind, directory):
        if kind == "pr":
            from test_github.test_pull_requests.utils import create_case
        else:
            from test_github.test_issues.utils import create_case
        return create_case(directory)

    def open(self):
        from unittest.mock import patch

        environment = {}
        for kind, server, prefix in (
            ("pr", PullRequestServer, "LAOMEDO_GITHUB_PR"),
            ("issue", IssueServer, "LAOMEDO_GITHUB_ISSUE"),
        ):
            directory = self.root / kind
            directory.mkdir()
            case = self.create_case(kind, directory)
            self.cases[kind] = case
            case.gateway.feedback_grants = {"owner/repo#1": "grant"}
            token = "synthetic-host-service-bearer-" + "x" * 32
            token_file = directory / "service-token"
            token_file.write_text(token, encoding="utf-8")
            service = server(case.gateway, token, port=0)
            self.services.append(service)
            thread = Thread(target=service.serve_forever, daemon=True)
            thread.start()
            self.threads.append(thread)
            environment[prefix + "_URL"] = f"http://127.0.0.1:{service.server_port}"
            environment[prefix + "_TOKEN_FILE"] = str(token_file)
        self.bindings.enter_context(patch.dict(os.environ, environment))
        return self

    def close(self):
        try:
            for service in self.services:
                service.shutdown()
                service.server_close()
            for thread in self.threads:
                thread.join(timeout=5)
        finally:
            self.bindings.close()
            self.temporary.cleanup()
