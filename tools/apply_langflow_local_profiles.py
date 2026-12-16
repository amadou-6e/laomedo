"""Install the local-profile UI alongside the maintained pinned viewer overlay."""

from pathlib import Path
import shutil


def apply_profiles(checkout: Path, source: Path):
    """Require exact pinned anchors; never silently edit an unrelated frontend."""
    frontend = checkout / "src/frontend/src"
    target = frontend / "components/laomedoProfiles"
    if target.exists() or not (frontend / "components/laomedoErrors").is_dir():
        raise SystemExit("profile_overlay_requires_fresh_viewer_overlay")
    routes = frontend / "routes.tsx"
    text = routes.read_text(encoding="utf-8")
    for before, after in (
        (
            'import LoginPage from "./pages/LoginPage";',
            'import LoginPage from "./pages/LoginPage";\nimport ProfileEntryGate from "@/components/laomedoProfiles/ProfileEntryGate";',
        ),
        ("<LoginPage />", "<ProfileEntryGate><LoginPage /></ProfileEntryGate>"),
        ("<SignUp />", "<ProfileEntryGate><SignUp /></ProfileEntryGate>"),
    ):
        if text.count(before) != 1:
            raise SystemExit("profile_route_anchor_missing")
        text = text.replace(before, after)
    menu = (
        frontend / "components/core/appHeaderComponent/components/AccountMenu/index.tsx"
    )
    menu_text = menu.read_text(encoding="utf-8")
    for before, after in (
        (
            "export const AccountMenu = () => {",
            'import useProfileSessionActions from "@/components/laomedoProfiles/useProfileSessionActions";\n\nexport const AccountMenu = () => {\n  const profileSession = useProfileSessionActions();',
        ),
        ("    mutationLogout();", '    profileSession.signOut("logout");'),
        ("    <HeaderMenu>", "    <><HeaderMenu>"),
        ("    </HeaderMenu>", "    </HeaderMenu>{profileSession.notice}</>"),
        (
            '<HeaderMenuItemButton onClick={handleLogout} icon="log-out">',
            '{profileSession.enabled && <HeaderMenuItemButton disabled={profileSession.busy} onClick={() => profileSession.signOut("switch")} icon="user">Switch profile</HeaderMenuItemButton>}\n              <HeaderMenuItemButton disabled={!profileSession.ready || profileSession.busy} onClick={handleLogout} icon="log-out">',
        ),
    ):
        if menu_text.count(before) != 1:
            raise SystemExit("profile_menu_anchor_missing")
        menu_text = menu_text.replace(before, after)
    header = (
        frontend / "components/core/appHeaderComponent/components/HeaderMenu/index.tsx"
    )
    header_text = header.read_text(encoding="utf-8")
    old_signature = (
        'export const HeaderMenuItemButton = ({ icon = "", onClick, children }) => ('
    )
    if header_text.count(old_signature) != 1:
        raise SystemExit("profile_header_anchor_missing")
    header_text = header_text.replace(
        old_signature,
        'export const HeaderMenuItemButton = ({ icon = "", onClick, children, disabled = false }) => (',
    )
    header_text = header_text.replace(
        "    onClick={onClick}", "    onClick={onClick}\n    disabled={disabled}", 1
    )
    logout = frontend / "controllers/API/queries/auth/use-post-logout.ts"
    logout_text = logout.read_text(encoding="utf-8")
    if logout_text.count("console.error(error);") != 1:
        raise SystemExit("profile_logout_anchor_missing")
    logout_text = logout_text.replace(
        "console.error(error);", 'console.error("Sign-out request failed.");'
    ).replace(
        'api.post(`${getURL("LOGOUT")}`)',
        'api.post(`${getURL("LOGOUT")}`, undefined, { timeout: 15000 })',
    )
    # A different preview can write the shared auto-login hint. In profile
    # mode the server must always receive logout to expire HttpOnly cookies.
    if logout_text.count("    if (autoLogin) {") != 1:
        raise SystemExit("profile_logout_policy_anchor_missing")
    logout_text = (
        'import { profileMode } from "@/components/laomedoProfiles/api";\n'
        + logout_text.replace(
            "    if (autoLogin) {",
            "    if (autoLogin && !(await profileMode().catch(() => true))) {",
        )
    )
    auth_context = frontend / "contexts/authContext.tsx"
    auth_text = auth_context.read_text(encoding="utf-8")
    auth_anchor = "      {children}"
    if auth_text.count(auth_anchor) != 1:
        raise SystemExit("profile_auth_context_anchor_missing")
    auth_text = (
        'import ProfileSessionSync from "@/components/laomedoProfiles/ProfileSessionSync";\n'
        + auth_text
    )
    auth_text = auth_text.replace(
        auth_anchor, "      <ProfileSessionSync />\n" + auth_anchor
    )
    app_init = frontend / "pages/AppInitPage/index.tsx"
    app_init_text = app_init.read_text(encoding="utf-8")
    session_user_anchor = "      setUserData(sessionData.user);\n"
    if app_init_text.count(session_user_anchor) != 1:
        raise SystemExit("profile_app_init_session_anchor_missing")
    app_init_text = app_init_text.replace(
        session_user_anchor,
        session_user_anchor
        + "      useAuthStore.getState().setUserData(sessionData.user);\n",
    )
    password_gate = (
        frontend / "customization/components/custom-settings-password-form-gate.tsx"
    )
    gate_text = password_gate.read_text(encoding="utf-8")
    if gate_text.count("  return <>{children}</>;") != 1:
        raise SystemExit("profile_password_gate_anchor_missing")
    gate_text = (
        'import ProfileIdentityMutationGate from "@/components/laomedoProfiles/ProfileIdentityMutationGate";\n'
        + gate_text
    )
    gate_text = gate_text.replace(
        "  return <>{children}</>;",
        "  return <ProfileIdentityMutationGate>{children}</ProfileIdentityMutationGate>;",
    )
    general = frontend / "pages/SettingsPage/pages/GeneralPage/index.tsx"
    general_text = general.read_text(encoding="utf-8")
    for before, after in (
        (
            "          <ProfilePictureFormComponent",
            "          <ProfileIdentityMutationGate><ProfilePictureFormComponent",
        ),
        (
            "            userData={userData}\n          />",
            "            userData={userData}\n          /></ProfileIdentityMutationGate>",
        ),
    ):
        if general_text.count(before) != 1:
            raise SystemExit("profile_picture_gate_anchor_missing")
        general_text = general_text.replace(before, after)
    general_text = (
        'import ProfileIdentityMutationGate from "@/components/laomedoProfiles/ProfileIdentityMutationGate";\n'
        + general_text
    )
    empty_page = frontend / "pages/MainPage/pages/empty-page.tsx"
    empty_text = empty_page.read_text(encoding="utf-8")
    tracking_anchor = "  const handleUserTrack = (key: string) => () => {"
    if empty_text.count(tracking_anchor) != 1:
        raise SystemExit("profile_tracking_anchor_missing")
    empty_text = (
        'import { profileMode } from "@/components/laomedoProfiles/api";\n'
        + empty_text.replace(
            tracking_anchor,
            "  const handleUserTrack = (key: string) => async () => {\n"
            "    // Profile mode refuses user-record mutations, including optional tracking.\n"
            "    if (await profileMode().catch(() => true)) return;",
        )
    )
    add_flow = frontend / "hooks/flows/use-add-flow.ts"
    add_flow_text = add_flow.read_text(encoding="utf-8")
    new_flow_anchor = "    const newFlow = createNewFlow(flowData!, folder_id, flow);\n"
    if add_flow_text.count(new_flow_anchor) != 1:
        raise SystemExit("profile_new_flow_anchor_missing")
    add_flow_text = (
        'import { connectionCapability } from "@/components/laomedoGitHubConnections/api";\n'
        + add_flow_text.replace(
            new_flow_anchor,
            new_flow_anchor
            + "    if (await connectionCapability()) newFlow.mcp_enabled = false;\n",
        )
    )
    text, settings, settings_text, connection_target = prepare_connections(
        checkout, source, text
    )
    graph_files = prepare_private_graph(checkout)
    shutil.copytree(source / "profiles", target)
    shutil.copytree(source / "githubConnections", connection_target)
    for path, contents in (
        (routes, text),
        (menu, menu_text),
        (header, header_text),
        (logout, logout_text),
        (auth_context, auth_text),
        (app_init, app_init_text),
        (password_gate, gate_text),
        (general, general_text),
        (empty_page, empty_text),
        (add_flow, add_flow_text),
        (settings, settings_text),
        *graph_files,
    ):
        path.write_text(contents, encoding="utf-8")


def prepare_private_graph(checkout: Path):
    """Bind both native transports to fresh private admission before effects."""
    api = checkout / "src/frontend/src/controllers/API/api.tsx"
    text = api.read_text(encoding="utf-8")
    for before, after in (
        (
            'import * as fetchIntercept from "fetch-intercept";',
            'import * as fetchIntercept from "fetch-intercept";\n'
            'import { isGraphAdmissionRead, privateGraphHeaders } from "@/components/laomedoProfiles/privateGraph";\n'
            'import { githubRunHeaders, forgetGitHubRunPlan } from "@/modals/github/interface/runApproval";',
        ),
        (
            "      request: (url, config) => {",
            "      request: async (url, config) => {\n"
            '        const request = typeof Request !== "undefined" && url instanceof Request ? url : undefined;\n'
            "        const requestUrl = request?.url ?? String(url);\n"
            "        config = { ...config, headers: Object.fromEntries(new Headers(config?.headers ?? request?.headers).entries()) };\n"
            "        const proof = await privateGraphHeaders(requestUrl, config.method ?? request?.method ?? 'GET',\n"
            "          async path => (await api.get(path, { signal: config.signal ?? request?.signal })).data,\n"
            "          () => useAuthStore.getState().userData?.id);\n"
            "        Object.assign(config.headers, proof);\n"
            "        forgetGitHubRunPlan(config.headers);\n"
            "        Object.assign(config.headers, await githubRunHeaders({\n"
            "          url: requestUrl, method: config.method ?? request?.method ?? 'GET',\n"
            "          readBody: () => config.body ?? request?.clone().text(), headers: proof,\n"
            "          signal: config.signal ?? request?.signal, currentProfile: () => useAuthStore.getState().userData?.id,\n"
            "        }));",
        ),
        (
            "          if (customShouldSkipAuthRefresh(error)) {",
            '          if (customShouldSkipAuthRefresh(error) || error?.config?.headers?.["x-laomedo-csrf"]) {',
        ),
        (
            "        return [url, config];\n      },\n    });",
            "        return [url, config];\n      },\n"
            "      response: response => { forgetGitHubRunPlan(response?.request?.headers); return response; },\n"
            "      responseError: error => { forgetGitHubRunPlan(error?.request?.headers); return Promise.reject(error); },\n"
            "    });",
        ),
        (
            "        if (!isExternalURL(url)) {",
            "        if (!isExternalURL(requestUrl) && new URL(requestUrl, window.location.origin).origin === window.location.origin) {",
        ),
        (
            "          checkDuplicateRequestAndStoreRequest(config);",
            "          if (!isGraphAdmissionRead(api.getUri(config), config.method ?? 'GET')) checkDuplicateRequestAndStoreRequest(config);",
        ),
        (
            "        const controller = new AbortController();",
            "        const controller = new AbortController();\n"
            "        const dispatchSignal = config.signal ? AbortSignal.any([controller.signal, config.signal as AbortSignal]) : controller.signal;",
        ),
        (
            "          signal: controller.signal,",
            "          signal: dispatchSignal,",
        ),
        (
            "        const currentOrigin = window.location.origin;",
            "        const proof = await privateGraphHeaders(api.getUri(config), config.method ?? 'GET',\n"
            "          async path => (await api.get(path, { signal: dispatchSignal })).data,\n"
            "          () => useAuthStore.getState().userData?.id);\n"
            "        for (const [key, value] of Object.entries(proof)) config.headers.set(key, value);\n\n"
            "        forgetGitHubRunPlan(config.headers);\n"
            "        const plan = await githubRunHeaders({ url: api.getUri(config), method: config.method ?? 'GET',\n"
            "          readBody: () => config.data, headers: proof, signal: dispatchSignal,\n"
            "          currentProfile: () => useAuthStore.getState().userData?.id });\n"
            "        for (const [key, value] of Object.entries(plan)) config.headers.set(key, value);\n\n"
            "        const currentOrigin = window.location.origin;",
        ),
        (
            "        setHealthCheckTimeout(null);",
            "        forgetGitHubRunPlan(response.config?.headers);\n        setHealthCheckTimeout(null);",
        ),
        (
            "      async (error: AxiosError) => {",
            "      async (error: AxiosError) => {\n        forgetGitHubRunPlan(error.config?.headers);\n        forgetGitHubRunPlan(error.response?.config?.headers);",
        ),
    ):
        if text.count(before) != 1:
            raise SystemExit("profile_private_graph_anchor_missing")
        text = text.replace(before, after)
    processor = (
        checkout / "src/frontend/src/controllers/API/services/request-processor.ts"
    )
    processor_text = processor.read_text(encoding="utf-8")
    before = "  if (!axios.isAxiosError(error) || axios.isCancel(error)) return false;"
    if processor_text.count(before) != 1:
        raise SystemExit("profile_private_graph_retry_anchor_missing")
    processor_text = processor_text.replace(
        before,
        before + '\n  if (error.config?.headers?.["x-laomedo-csrf"]) return false;',
    )
    return ((api, text), (processor, processor_text))


def prepare_connections(checkout: Path, source: Path, text: str):
    """Validate and prepare GitHub routes before writing any profile overlay files."""
    frontend = checkout / "src/frontend/src"
    target = frontend / "components/laomedoGitHubConnections"
    anchor = '<Route path="shortcuts" element={<ShortcutsPage />} />'
    if (
        target.exists()
        or not (source / "githubConnections").is_dir()
        or text.count(anchor) != 1
    ):
        raise SystemExit("connection_route_anchor_missing")
    text = (
        'import ConnectionManager from "@/components/laomedoGitHubConnections/ConnectionManager";\n'
        + text.replace(
            anchor, '<Route path="github" element={<ConnectionManager />} />\n' + anchor
        )
    )
    settings = frontend / "pages/SettingsPage/index.tsx"
    settings_text = settings.read_text(encoding="utf-8")
    anchor = "  const { t } = useTranslation();"
    nav_anchor = (
        '  sidebarNavItems.push(\n    {\n      title: t("settings.nav.mcpServers"),'
    )
    if settings_text.count(anchor) != 1 or settings_text.count(nav_anchor) != 1:
        raise SystemExit("connection_settings_anchor_missing")
    settings_text = 'import { useEffect, useState } from "react";\n' 'import { connectionCapability } from "@/components/laomedoGitHubConnections/api";\n' + settings_text.replace(
        anchor,
        anchor
        + "\n  const [privateConnections, setPrivateConnections] = useState(false);\n"
        "  useEffect(() => { let active = true; connectionCapability().then(value => { if (active) setPrivateConnections(value); }); return () => { active = false; }; }, []);",
    ).replace(
        nav_anchor,
        '  if (privateConnections) sidebarNavItems.push({ title: "GitHub connections", href: "/settings/github", icon: <span className="inline-flex size-4 shrink-0 items-center justify-center [&>span]:!size-4 [&_svg]:size-4 [&_path]:fill-current"><ForwardedIconComponent name="Github" className="w-4" /></span> });\n'
        + nav_anchor,
    )
    return text, settings, settings_text, target
