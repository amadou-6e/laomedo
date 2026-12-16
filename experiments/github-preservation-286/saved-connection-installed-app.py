"""Verify installed app restart and owner isolation with synthetic GitHub custody."""

import argparse
import asyncio
from contextlib import closing
from pathlib import Path
import runpy
import sqlite3
import sys
from time import time
import unittest
from uuid import UUID

import httpx
from pydantic import SecretStr


def suite(production, installed):
    """Use the pinned installed runtime and its accompanying test fixtures."""
    sys.path[:0] = [str(installed), str(production / "tests")]
    import laomedo
    from laomedo.agents.activity.models import CaptureIdentity
    from laomedo.agents.activity.store import ActivityStore
    from laomedo.github.connections.journal import GitHubConnectionJournal
    from laomedo.github.connections.models import GitHubConnectionScope
    from laomedo.host.credentials.github.vault import WindowsCredentialVault
    from support.app_launch import InstalledAppFixture
    from test_github.test_connections.test_service import GitHubConnectionServiceTests

    assert Path(laomedo.__file__).is_relative_to(installed)
    clean_targets = runpy.run_path(
        str(Path(__file__).with_name("saved-connection-restart.py"))
    )["clean_native_targets"]

    class InstalledRestart(GitHubConnectionServiceTests):
        async def open_profile(self, client, name):
            profile = await client.post(
                "/api/v1/laomedo/profiles",
                json={"name": name, "pin": "000123", "confirmation": "000123"},
            )
            self.assertEqual(profile.status_code, 201)
            login = await client.post(
                "/api/v1/login", data={"username": name, "password": "000123"}
            )
            self.assertEqual(login.status_code, 200)
            return profile.json()["id"]

        async def verify_installed_restart(self):
            fixture = InstalledAppFixture()
            self.addCleanup(fixture.close)
            await asyncio.to_thread(fixture.prepare)
            await asyncio.to_thread(fixture.start)
            runtime = fixture.settings.state / "private-github"
            journal_path = runtime / "connections.sqlite"
            client_options = {
                "base_url": fixture.origin,
                "trust_env": False,
                "headers": {"origin": fixture.origin, "sec-fetch-site": "same-origin"},
                "timeout": 30,
            }
            async with (
                httpx.AsyncClient(**client_options) as owner,
                httpx.AsyncClient(**client_options) as foreign,
                httpx.AsyncClient(**client_options) as anonymous,
            ):
                profile_id = await self.open_profile(owner, "Synthetic GitHub owner")
                await self.open_profile(foreign, "Synthetic foreign profile")
                lease = await owner.get("/api/v1/laomedo/private-session")
                self.assertEqual(lease.status_code, 200)
                created = await owner.post(
                    "/api/v1/flows/",
                    json={"name": "Synthetic retained flow", "data": None},
                    headers={"X-Laomedo-CSRF": lease.json()["csrf_token"]},
                )
                self.assertEqual(created.status_code, 201)
                flow_id = created.json()["id"]
                ActivityStore(fixture.settings.activity_db).start(
                    CaptureIdentity(
                        owner=profile_id, flow=flow_id, node="synthetic-app-restart"
                    )
                )
                first_process = fixture.process.pid
                await asyncio.to_thread(fixture.stop)
                self.owner = UUID(profile_id)
                self.addCleanup(
                    clean_targets,
                    runtime,
                    self.owner,
                    journal_name="connections.sqlite",
                )
                self.addCleanup(fixture.stop)
                self.journal = GitHubConnectionJournal(journal_path)
                self.vault = WindowsCredentialVault()
                self.scope = GitHubConnectionScope(
                    owner_id=self.owner,
                    lease_binding=SecretStr("synthetic-seed-lease"),
                    check=self.admit,
                )
                self.now = self.oauth.now = time()
                self.service = self.new_service()
                connection_id = await self.ready("browser")
                await asyncio.to_thread(fixture.start)
                self.assertNotEqual(fixture.process.pid, first_process)
                index = "/api/v1/laomedo/github-connections"
                owned = await owner.get(index)
                self.assertEqual(owned.status_code, 200)
                self.assertEqual(owned.headers["cache-control"], "no-store")
                entries = owned.json()["index"]["connections"]
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0]["connection"]["id"], str(connection_id))
                self.assertEqual(entries[0]["availability"], "ready")
                self.assertNotIn("secret_reference", entries[0]["connection"])
                other_index = await foreign.get(index)
                self.assertEqual(other_index.status_code, 200)
                self.assertEqual(other_index.json()["index"]["connections"], [])
                self.assertIn((await anonymous.get(index)).status_code, {401, 403})
                flow = await owner.get(f"/api/v1/flows/{flow_id}")
                self.assertEqual(flow.status_code, 200)
                self.assertEqual(flow.json()["name"], "Synthetic retained flow")
                runs = await owner.get(f"/api/v1/laomedo/agent-executions/{flow_id}")
                self.assertEqual(runs.status_code, 200)
                self.assertEqual(len(runs.json()["runs"]), 1)
                connected_process = fixture.process.pid
                await asyncio.to_thread(fixture.stop)
                await asyncio.to_thread(fixture.start)
                self.assertNotEqual(fixture.process.pid, connected_process)
                restored = await owner.get(index)
                self.assertEqual(restored.status_code, 200)
                self.assertEqual(restored.json()["index"]["connections"], entries)
                self.assertIn(
                    (await foreign.get(f"/api/v1/flows/{flow_id}")).status_code,
                    {403, 404},
                )
            await asyncio.to_thread(fixture.stop)
            state = fixture.settings.state
            with (
                closing(sqlite3.connect(state / "langflow/flow.db")) as identity,
                closing(sqlite3.connect(state / "operations/flow.db")) as operations,
            ):
                self.assertEqual(
                    identity.execute("SELECT COUNT(*) FROM flow").fetchone()[0], 0
                )
                self.assertEqual(
                    operations.execute("SELECT COUNT(*) FROM flow").fetchone()[0], 1
                )
            for path in (
                journal_path,
                state / "operations/flow.db",
                state / "langflow/flow.db",
            ):
                for marker in (b"synthetic-access", b"synthetic-app-secret"):
                    self.assertNotIn(marker, path.read_bytes())

    return unittest.TestSuite([InstalledRestart("verify_installed_restart")])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("production", type=Path)
    parser.add_argument("installed", type=Path)
    args = parser.parse_args()
    result = unittest.TextTestRunner(verbosity=2).run(
        suite(args.production, args.installed)
    )
    raise SystemExit(not result.wasSuccessful())
