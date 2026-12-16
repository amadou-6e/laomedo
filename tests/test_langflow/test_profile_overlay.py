"""Profile installer controls on local files; no app, network or model execution."""

from runpy import run_path
from pathlib import Path
import tempfile
import unittest

from support.paths import repository_root

apply_profiles = run_path(
    str(repository_root() / "tools/apply_langflow_local_profiles.py")
)["apply_profiles"]


class ProfileOverlayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.frontend = self.root / "checkout/src/frontend/src"
        (self.frontend / "components/laomedoErrors").mkdir(parents=True)
        self.source = self.root / "overlay"
        (self.source / "profiles").mkdir(parents=True)
        (self.source / "profiles/Profile.tsx").write_bytes(b"profile asset\n")
        (self.source / "githubConnections").mkdir()
        (self.source / "githubConnections/ConnectionManager.tsx").write_bytes(
            b"github asset\n"
        )
        self.inputs = {
            "routes.tsx": 'import LoginPage from "./pages/LoginPage";\n<LoginPage />\n<SignUp />\n<Route path="shortcuts" element={<ShortcutsPage />} />\n',
            "pages/SettingsPage/index.tsx": '  const { t } = useTranslation();\n  sidebarNavItems.push(\n    {\n      title: t("settings.nav.mcpServers"),\n',
            "components/core/appHeaderComponent/components/AccountMenu/index.tsx": 'export const AccountMenu = () => {\n    mutationLogout();\n    <HeaderMenu>\n    </HeaderMenu>\n<HeaderMenuItemButton onClick={handleLogout} icon="log-out">\n',
            "components/core/appHeaderComponent/components/HeaderMenu/index.tsx": 'export const HeaderMenuItemButton = ({ icon = "", onClick, children }) => (\n    onClick={onClick}\n',
            "controllers/API/queries/auth/use-post-logout.ts": 'console.error(error);\n    if (autoLogin) {\napi.post(`${getURL("LOGOUT")}`)\n',
            "contexts/authContext.tsx": "      {children}\n",
            "pages/AppInitPage/index.tsx": "      setUserData(sessionData.user);\n      setIsAuthenticated(true);\n",
            "customization/components/custom-settings-password-form-gate.tsx": "  return <>{children}</>;\n",
            "pages/SettingsPage/pages/GeneralPage/index.tsx": "          <ProfilePictureFormComponent\n            userData={userData}\n          />\n",
            "pages/MainPage/pages/empty-page.tsx": "  const handleUserTrack = (key: string) => () => {\n",
            "hooks/flows/use-add-flow.ts": "    const newFlow = createNewFlow(flowData!, folder_id, flow);\n",
            "controllers/API/api.tsx": (
                'import * as fetchIntercept from "fetch-intercept";\n'
                "      request: (url, config) => {\n"
                "        if (!isExternalURL(url)) {\n"
                "        return [url, config];\n      },\n    });\n"
                "        const controller = new AbortController();\n"
                "          checkDuplicateRequestAndStoreRequest(config);\n"
                "        const currentOrigin = window.location.origin;\n"
                "          signal: controller.signal,\n"
                "        setHealthCheckTimeout(null);\n"
                "      async (error: AxiosError) => {\n"
                "          if (customShouldSkipAuthRefresh(error)) {\n"
            ),
            "controllers/API/services/request-processor.ts": "  if (!axios.isAxiosError(error) || axios.isCancel(error)) return false;\n",
        }
        for relative, text in self.inputs.items():
            path = self.frontend / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def test_missing_late_anchor_preserves_every_file_and_adds_no_profile_assets(self):
        for relative, code in (
            ("contexts/authContext.tsx", "profile_auth_context_anchor_missing"),
            ("pages/AppInitPage/index.tsx", "profile_app_init_session_anchor_missing"),
            (
                "customization/components/custom-settings-password-form-gate.tsx",
                "profile_password_gate_anchor_missing",
            ),
            (
                "pages/SettingsPage/pages/GeneralPage/index.tsx",
                "profile_picture_gate_anchor_missing",
            ),
            ("pages/MainPage/pages/empty-page.tsx", "profile_tracking_anchor_missing"),
            ("hooks/flows/use-add-flow.ts", "profile_new_flow_anchor_missing"),
            ("pages/SettingsPage/index.tsx", "connection_settings_anchor_missing"),
            ("controllers/API/api.tsx", "profile_private_graph_anchor_missing"),
            (
                "controllers/API/services/request-processor.ts",
                "profile_private_graph_retry_anchor_missing",
            ),
        ):
            with self.subTest(anchor=relative):
                path = self.frontend / relative
                original = path.read_bytes()
                path.write_bytes(b"unsupported upstream layout\n")
                before = {
                    p: p.read_bytes() for p in self.frontend.rglob("*") if p.is_file()
                }
                with self.assertRaisesRegex(SystemExit, "^" + code + "$"):
                    apply_profiles(self.root / "checkout", self.source)
                self.assertEqual(
                    {
                        p: p.read_bytes()
                        for p in self.frontend.rglob("*")
                        if p.is_file()
                    },
                    before,
                )
                self.assertFalse(
                    (self.frontend / "components/laomedoProfiles").exists()
                )
                path.write_bytes(original)

    def test_valid_overlay_writes_routes_and_exact_profile_assets(self):
        apply_profiles(self.root / "checkout", self.source)
        self.assertIn(
            "<ProfileEntryGate><LoginPage />",
            (self.frontend / "routes.tsx").read_text(),
        )
        self.assertIn(
            "if (autoLogin && !(await profileMode().catch(() => true)))",
            (
                self.frontend / "controllers/API/queries/auth/use-post-logout.ts"
            ).read_text(),
        )
        self.assertIn(
            "<ProfileSessionSync />",
            (self.frontend / "contexts/authContext.tsx").read_text(),
        )
        self.assertIn(
            "setUserData(sessionData.user);\n"
            "      useAuthStore.getState().setUserData(sessionData.user);\n"
            "      setIsAuthenticated(true);",
            (self.frontend / "pages/AppInitPage/index.tsx").read_text(),
        )
        self.assertIn(
            "if (await connectionCapability()) newFlow.mcp_enabled = false;",
            (self.frontend / "hooks/flows/use-add-flow.ts").read_text(),
        )
        self.assertEqual(
            (self.frontend / "components/laomedoProfiles/Profile.tsx").read_bytes(),
            b"profile asset\n",
        )
        self.assertIn(
            '<Route path="github"', (self.frontend / "routes.tsx").read_text()
        )
        self.assertIn(
            "GitHub connections",
            (self.frontend / "pages/SettingsPage/index.tsx").read_text(),
        )
        self.assertEqual(
            (
                self.frontend
                / "components/laomedoGitHubConnections/ConnectionManager.tsx"
            ).read_bytes(),
            b"github asset\n",
        )
