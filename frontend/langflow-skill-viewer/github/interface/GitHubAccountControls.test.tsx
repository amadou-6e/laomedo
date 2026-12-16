import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import GitHubAccountControls from "./GitHubAccountControls";
import { connectionRequest } from "@/components/laomedoGitHubConnections/api";
import { nodeConnectionCapabilities, privateNodeRequest } from "./api";

const mockNode: any = {};
const mockSetNode = jest.fn((_id, update) => Object.assign(mockNode, update(mockNode)));
let mockInvalidate: () => void;
jest.mock("@/stores/flowStore", () => ({ __esModule: true, default: (select: any) => select({ setNode: mockSetNode }) }));
jest.mock("@/stores/authStore", () => ({ __esModule: true, default: (select: any) => select({ userData: { id: "profile" } }) }));
jest.mock("@/components/laomedoGitHubConnections/api", () => ({ connectionRequest: jest.fn() }));
jest.mock("./api", () => ({ nodeConnectionCapabilities: jest.fn(), privateNodeRequest: jest.fn() }));
jest.mock("@/modals/skillFilesModal/private/api", () => ({ subscribePrivateInvalidation: (clear: () => void) => { mockInvalidate = clear; return () => {}; } }));
const connection = connectionRequest as jest.Mock;
const discover = privateNodeRequest as jest.Mock;
const index = { index: { connections: [
  { connection: { id: "account-1", state: "ready", principal: { login: "owner" }, repositories: [{ id: 7, full_name: "owner/repo" }] } },
  { connection: { id: "account-2", state: "reauthorization_required", principal: { login: "other" }, repositories: [] } },
] } };
const data = () => ({ id: "node", node: mockNode.data.node });

beforeEach(() => {
  jest.clearAllMocks();
  (nodeConnectionCapabilities as jest.Mock).mockResolvedValue({ enabled: true, host: true });
  connection.mockResolvedValue(index);
  discover.mockResolvedValue({ prs: [{ choice: "#7 Private PR", state: "open", labels: ["bug"] }, { choice: "#8 Closed PR", state: "closed", labels: [] }], issues: [{ choice: "#7 Private Issue" }] });
  Object.assign(mockNode, { data: { node: { template: {
    github_connection: { value: "account-1" }, repository_url: { value: "https://github.com/owner/repo" },
    pr_choice: { value: "#7 Old title", options: ["#7 Old title"] }, issue_choice: { value: "#7 Old title", options: ["#7 Old title"] },
    state: { value: "open" }, labels: { value: ["bug"], options: ["Private old label"] },
  } } } });
});

test.each(["issue", "pr"] as const)("%s selects with the keyboard and persists only the target number", async kind => {
  render(<GitHubAccountControls data={data()} kind={kind} mode="selector" />);
  await waitFor(() => expect(discover).toHaveBeenCalled());
  const search = screen.getByRole("combobox", { name: kind === "pr" ? "Pull request" : "Issue" });
  await waitFor(() => expect(search).toBeEnabled());
  fireEvent.focus(search);
  fireEvent.change(search, { target: { value: kind === "pr" ? "state:open label:bug" : "private" } });
  expect(screen.getByRole("option", { name: kind === "pr" ? "#7 Private PR" : "#7 Private Issue" })).toBeInTheDocument();
  expect(screen.queryByRole("option", { name: "#8 Closed PR" })).not.toBeInTheDocument();
  fireEvent.keyDown(search, { key: "ArrowDown" }); fireEvent.keyDown(search, { key: "Enter" });
  const field = kind === "pr" ? "pr_choice" : "issue_choice";
  expect(mockNode.data.node.template[field].value).toBe("#7");
  expect(mockNode.data.node.template[field].options).toEqual([]);
  expect(JSON.stringify(mockNode.data.node.template)).not.toContain(`Private ${kind === "pr" ? "PR" : "Issue"}`);
  expect(discover.mock.calls[0][1]).toEqual({ connection_id: "account-1", repository_url: "https://github.com/owner/repo", kind, labels: kind === "pr" ? [] : ["bug"], state: kind === "pr" ? "all" : "open" });
});

test.each(["issue", "pr"] as const)("%s account changes clear dependent choices and show reconnect status", async kind => {
  render(<GitHubAccountControls data={data()} kind={kind} mode="account" />);
  const account = screen.getByRole("combobox", { name: "Connection" });
  await waitFor(() => expect(account).toBeEnabled());
  expect(await screen.findByRole("option", { name: "@other — Reconnect required" })).toBeDisabled();
  fireEvent.change(account, { target: { value: "host" } });
  const template = mockNode.data.node.template;
  expect(template.github_connection.value).toBe("host");
  expect(template.repository_url.value).toBe("");
  expect(template.labels.value).toEqual([]);
  expect(template.labels.options).toEqual([]);
  expect(template[kind === "pr" ? "pr_choice" : "issue_choice"].value).toBe("");
});

test("a foreign saved identifier is not given an account name or used for discovery", async () => {
  mockNode.data.node.template.github_connection.value = "foreign-id";
  render(<GitHubAccountControls data={data()} kind="pr" mode="account" />);
  await screen.findByRole("option", { name: "@owner — Connected" });
  expect(screen.getByRole("option", { name: "Connection unavailable" })).toBeDisabled();
  expect(discover).not.toHaveBeenCalled();
});

test("an unconfigured host service is disabled and no account is chosen implicitly", async () => {
  (nodeConnectionCapabilities as jest.Mock).mockResolvedValue({ enabled: true, host: false });
  mockNode.data.node.template.github_connection.value = "";
  render(<GitHubAccountControls data={data()} kind="issue" mode="account" />);
  expect(await screen.findByRole("option", { name: "Configured host connection — Not configured" })).toBeDisabled();
  await screen.findByRole("option", { name: "@owner — Connected" });
  expect(screen.getByRole("combobox", { name: "Connection" })).toHaveValue("");
  expect(discover).not.toHaveBeenCalled();
});

test("invalidation blocks late private choices until an explicit refresh", async () => {
  let resolve: (value: unknown) => void = () => {};
  discover.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  render(<GitHubAccountControls data={data()} kind="pr" mode="selector" />);
  await waitFor(() => expect(discover).toHaveBeenCalledTimes(1));
  act(() => mockInvalidate());
  expect(discover.mock.calls[0][2].aborted).toBe(true);
  await act(async () => resolve({ prs: [{ choice: "#7 Late private title" }] }));
  expect(screen.queryByText(/Late private title/)).toBeNull();
  expect(screen.getByRole("alert")).toHaveTextContent("Account access changed");
  expect(mockNode.data.node.template.pr_choice.value).toBe("#7");
  expect(discover).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Refresh pull requests" }));
  await waitFor(() => expect(discover).toHaveBeenCalledTimes(2));
});

test("invalidation also discards pending account metadata", async () => {
  let resolve: (value: unknown) => void = () => {};
  connection.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  render(<GitHubAccountControls data={data()} kind="pr" mode="account" />);
  await waitFor(() => expect(connection).toHaveBeenCalledTimes(1));
  act(() => mockInvalidate());
  await act(async () => resolve(index));
  expect(screen.queryByRole("option", { name: "@owner — Connected" })).toBeNull();
  expect(screen.getByRole("option", { name: "Connection unavailable" })).toBeInTheDocument();
});

test("a repository outside the selected account never starts discovery", async () => {
  mockNode.data.node.template.repository_url.value = "https://github.com/other/private";
  render(<GitHubAccountControls data={data()} kind="issue" mode="selector" />);
  await screen.findByText("Repository not available to this account.");
  expect(discover).not.toHaveBeenCalled();
  expect(mockNode.data.node.template.issue_choice.value).toBe("");
});

test("refresh failures never render provider text", async () => {
  discover.mockRejectedValue(Error("private-token-detail"));
  render(<GitHubAccountControls data={data()} kind="issue" mode="selector" />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Unable to load issues");
  expect(screen.queryByText(/private-token-detail/)).toBeNull();
  expect(mockNode.data.node.template.issue_choice.value).toBe("#7");
  expect(mockNode.data.node.template.issue_choice.options).toEqual([]);
});

test("a connection awaiting reconnection preserves its configured numeric target", async () => {
  mockNode.data.node.template.github_connection.value = "account-2";
  render(<GitHubAccountControls data={data()} kind="pr" mode="selector" />);
  await screen.findByText("Sign in again to use this account.");
  expect(discover).not.toHaveBeenCalled();
  expect(mockNode.data.node.template.pr_choice.value).toBe("#7");
});

test("a configured host does not implicitly select a blank connection", async () => {
  mockNode.data.node.template.github_connection.value = "";
  render(<GitHubAccountControls data={data()} kind="pr" mode="account" />);
  await screen.findByRole("option", { name: "@owner — Connected" });
  expect(screen.getByRole("combobox", { name: "Connection" })).toHaveValue("");
  expect(screen.getByRole("option", { name: "Choose a connection" })).toBeDisabled();
});

test("an explicit host selection never performs saved-account discovery", async () => {
  mockNode.data.node.template.github_connection.value = "host";
  const { rerender } = render(<GitHubAccountControls data={data()} kind="pr" mode="account" />);
  await screen.findByRole("option", { name: "@owner — Connected" });
  expect(screen.getByRole("combobox", { name: "Connection" })).toHaveValue("host");
  expect(screen.queryByRole("option", { name: "Connection unavailable" })).toBeNull();
  rerender(<GitHubAccountControls data={data()} kind="pr" mode="selector" />);
  expect(discover).not.toHaveBeenCalled();
  expect(screen.queryByRole("combobox")).toBeNull();
});

test("successful discovery clears a target which is no longer available", async () => {
  discover.mockResolvedValue({ issues: [{ choice: "#8 Other issue" }] });
  render(<GitHubAccountControls data={data()} kind="issue" mode="selector" />);
  await waitFor(() => expect(discover).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(mockNode.data.node.template.issue_choice.value).toBe(""));
});

test("private Issue labels come from the selected repository without persisting available options", async () => {
  discover.mockResolvedValue({ labels: ["bug", "Private available label"], issues: [] });
  const { rerender } = render(<GitHubAccountControls data={data()} kind="issue" mode="labels" />);
  await waitFor(() => expect(discover).toHaveBeenCalledTimes(1));
  const trigger = screen.getByRole("button", { name: "Labels" });
  await waitFor(() => expect(trigger).toBeEnabled());
  expect(discover.mock.calls[0][1]).toMatchObject({ connection_id: "account-1", labels: [], state: "all" });
  expect(mockNode.data.node.template.labels.options).toEqual([]);
  fireEvent.click(trigger);
  const label = await screen.findByRole("checkbox", { name: "Private available label" });
  expect(screen.queryByText("Private old label")).toBeNull();
  expect(JSON.stringify(mockNode.data.node.template)).not.toContain("Private available label");
  fireEvent.change(screen.getByRole("searchbox", { name: "Search labels" }), { target: { value: "private" } });
  expect(screen.queryByRole("checkbox", { name: "bug" })).toBeNull();
  fireEvent.click(label);
  expect(mockNode.data.node.template.labels.value).toEqual(["bug", "Private available label"]);
  expect(mockNode.data.node.template.issue_choice.value).toBe("");
  rerender(<GitHubAccountControls data={data()} kind="issue" mode="labels" />);
  expect(discover).toHaveBeenCalledTimes(1);
  act(() => mockInvalidate());
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.getByRole("button", { name: "Labels" })).toBeDisabled();
});

test("label invalidation withholds late private options and preserves filters", async () => {
  let resolve: (value: unknown) => void = () => {};
  discover.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  render(<GitHubAccountControls data={data()} kind="issue" mode="labels" />);
  await waitFor(() => expect(discover).toHaveBeenCalledTimes(1));
  act(() => mockInvalidate());
  await act(async () => resolve({ labels: ["Late private label"], issues: [] }));
  expect(screen.queryByText("Late private label")).toBeNull();
  expect(mockNode.data.node.template.labels.value).toEqual(["bug"]);
  expect(mockNode.data.node.template.labels.options).toEqual([]);
  expect(mockNode.data.node.template.issue_choice.value).toBe("#7 Old title");
});
