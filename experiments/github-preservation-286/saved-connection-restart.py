"""Exercise a reopened connection journal and new run admission with mock OAuth."""

import asyncio
from contextlib import closing
from pathlib import Path
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from uuid import UUID, uuid4

from pydantic import SecretStr

from laomedo.github.connections.errors import GitHubReauthorizationRequired
from laomedo.github.connections.journal import GitHubConnectionJournal
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.node_runs.access import GitHubNodeReadSession
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import GitHubNodeSelection, GitHubWorkerReadRequest
from laomedo.github.node_runs.worker_access import GitHubWorkerReadSession
from laomedo.host.credentials.github.vault import WindowsCredentialVault
from test_github.test_connections.test_service import GitHubConnectionServiceTests


class SavedConnectionRestart(GitHubConnectionServiceTests):
    async def verify_restart(self):
        connection_id = await self.ready("browser")
        await self.verify_renewal(connection_id, exchanges=1)

    async def verify_renewal(self, connection_id, *, exchanges):
        original = self.journal.get(self.owner, connection_id)
        self.now = original.access_expires_at + 1
        self.oauth.now = self.now
        self.journal = GitHubConnectionJournal(self.journal.path)
        self.service = self.new_service()
        authority = GitHubRunAuthority(self.service)
        selections = tuple(
            GitHubNodeSelection(
                vertex_id=name,
                kind=kind,
                connection_id=connection_id,
                repository=original.repositories[0],
                number=12,
                operations=("modify",),
            )
            for name, kind in (("issue-1", "issue"), ("pr-1", "pr"))
        )
        graph = {"nodes": [{"id": node.vertex_id} for node in selections], "edges": []}
        flow_id, job_id = uuid4(), uuid4()
        reference, admissions = await authority.prepare(
            self.scope, flow_id, graph, selections
        )
        reloaded = self.journal.get(self.owner, connection_id)
        self.assertEqual(self.oauth.exchanges, exchanges)
        self.assertEqual(self.oauth.refreshes, 1)
        self.assertGreater(reloaded.generation, original.generation)
        self.assertEqual(reloaded.repositories, original.repositories)
        self.assertTrue(
            all(node.generation == reloaded.generation for node in admissions)
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await authority.admit(
                reference,
                self.scope,
                flow_id=flow_id,
                graph=graph,
                selections=selections,
                job_id=job_id,
                approved=False,
            )
        reference, _ = await authority.prepare(self.scope, flow_id, graph, selections)
        await authority.admit(
            reference,
            self.scope,
            flow_id=flow_id,
            graph=graph,
            selections=selections,
            job_id=job_id,
            approved=True,
        )
        capability = authority.issue_worker(job_id, deadline=authority.clock() + 60)
        for selection in selections:
            request = GitHubWorkerReadRequest(
                job_id=job_id, vertex_id=selection.vertex_id, labels=[], state="open"
            )
            worker = GitHubWorkerReadSession(authority, capability, request)
            worker_scope = (await worker.authorize()).scope
            authorization, _ = await authority.resolve_worker(
                capability, job_id=job_id, vertex_id=selection.vertex_id
            )
            credential_read = GitHubNodeReadSession(
                self.service,
                worker_scope,
                authorization,
                loop=asyncio.get_running_loop(),
            )
            self.assertTrue(
                await asyncio.wait_for(credential_read.credential(), timeout=2)
            )
        self.assertEqual(self.oauth.refreshes, 1)
        await self.service.disconnect(self.scope, connection_id, reloaded.generation)
        for selection in selections:
            with self.assertRaises(
                (GitHubNodeAuthorizationError, GitHubReauthorizationRequired)
            ):
                await authority.resolve_worker(
                    capability, job_id=job_id, vertex_id=selection.vertex_id
                )


class WindowsSavedConnectionRestart(SavedConnectionRestart):
    """Use a new UUID and journal for every probe, never the active app storage."""

    def use_native_custody(self, directory, owner):
        self.owner = owner
        self.journal = GitHubConnectionJournal(directory / "probe.sqlite")
        self.vault = WindowsCredentialVault()
        self.scope = GitHubConnectionScope(
            owner_id=owner,
            lease_binding=SecretStr("synthetic-probe-lease"),
            check=self.admit,
        )
        self.service = self.new_service()

    async def prepare_native(self):
        directory = Path(sys.argv[2])
        owner = UUID(sys.argv[3])
        self.use_native_custody(directory, owner)
        connection_id = await self.ready("browser")
        (directory / "connection-id").write_text(str(connection_id), encoding="ascii")

    async def resume_native(self):
        directory = Path(sys.argv[2])
        owner = UUID(sys.argv[3])
        self.use_native_custody(directory, owner)
        connection_id = UUID((directory / "connection-id").read_text(encoding="ascii"))
        await self.verify_renewal(connection_id, exchanges=0)
        self.assertNotIn(b"synthetic-access", self.journal.path.read_bytes())
        self.assertNotIn(b"synthetic-app-secret", self.journal.path.read_bytes())


def clean_native_targets(directory, owner, *, journal_name="probe.sqlite"):
    """Remove only target UUIDs inventoried in this invocation's fresh journal."""
    journal = directory / journal_name
    if not journal.is_file():
        return 0
    with closing(sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True)) as db:
        targets = db.execute(
            "SELECT id FROM github_secrets WHERE owner_id = ?", (str(owner),)
        ).fetchall()
    if targets:
        vault = WindowsCredentialVault()
        for (reference,) in targets:
            vault.remove(UUID(reference))
    return len(targets)


def run_native_processes():
    owner = uuid4()
    permitted_environment = {
        "SYSTEMROOT",
        "WINDIR",
        "PATH",
        "PYTHONPATH",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "COMPUTERNAME",
    }
    environment = {
        name: value
        for name, value in os.environ.items()
        if name.upper() in permitted_environment
    }
    with tempfile.TemporaryDirectory(prefix="laomedo-synthetic-vault-") as temporary:
        directory = Path(temporary).resolve()
        try:
            for phase in ("prepare_native", "resume_native"):
                subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        phase,
                        str(directory),
                        str(owner),
                    ],
                    check=True,
                    timeout=30,
                    cwd=directory,
                    env=environment,
                )
        finally:
            count = clean_native_targets(directory, owner)
            print(f"Verified absence of {count} task-owned vault targets")


if __name__ == "__main__":
    if sys.argv[1:] == ["--native-windows-vault"]:
        run_native_processes()
        raise SystemExit(0)
    if len(sys.argv) == 4 and sys.argv[1] in ("prepare_native", "resume_native"):
        suite = unittest.TestSuite([WindowsSavedConnectionRestart(sys.argv[1])])
        raise SystemExit(
            not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
        )
    suite = unittest.TestSuite([SavedConnectionRestart("verify_restart")])
    raise SystemExit(
        not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    )
