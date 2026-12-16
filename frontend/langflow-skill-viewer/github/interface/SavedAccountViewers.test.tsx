import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import IssueViewerModal from "../issues/IssueViewerModal";
import PRViewerModal from "../pull_requests/PRViewerModal";
import { privateNodeRequest } from "./api";
import { api } from "@/controllers/API/api";

let mockInvalidate: () => void;
jest.mock("./api", () => ({ privateNodeRequest: jest.fn() }));
jest.mock("@/controllers/API/api", () => ({ api: { post: jest.fn() } }));
jest.mock("@/customization/utils/urls", () => ({ getBaseUrl: () => "/api/v1/" }));
jest.mock("@/modals/skillFilesModal/private/api", () => ({ subscribePrivateInvalidation: (clear: () => void) => { mockInvalidate = clear; return () => {}; } }));
jest.mock("@/modals/baseModal", () => {
  const Modal = ({ open, children }: any) => open ? <div role="dialog">{children}</div> : null;
  Modal.Header = ({ children }: any) => <header>{children}</header>;
  Modal.Content = ({ children }: any) => <main>{children}</main>;
  return { __esModule: true, default: Modal };
});
const read = privateNodeRequest as jest.Mock;
const cases = [
  { kind: "issue" as const, Viewer: IssueViewerModal, field: "issue_choice", label: "issue", path: "issues" },
  { kind: "pr" as const, Viewer: PRViewerModal, field: "pr_choice", label: "PR", path: "pull" },
];
const resource = (path: string) => ({ number: 7, url: `https://github.com/owner/private/${path}/7`, title: "Private target", body: "Private content", state: "open", labels: [], updated_at: "before", head: { branch: "topic", sha: "a".repeat(40) }, base: "main", draft: false, merged: false });
const template = (field: string) => ({ github_connection: { value: "selected-account" }, repository_url: { value: "https://github.com/owner/private" }, [field]: { value: "#7" }, labels: { value: [] }, state: { value: "open" } });
beforeEach(() => jest.clearAllMocks());

test.each(cases)("$kind compact picker inspection uses only the selected saved account", async ({ kind, Viewer, field, path }) => {
  read.mockResolvedValue({ [kind]: resource(path), fetched_at: "now" });
  render(<Viewer template={template(field)} open setOpen={() => {}} />);
  await screen.findByTestId(`${kind}-viewer-content`);
  expect(read.mock.calls[0][0]).toBe("inspect");
  expect(read.mock.calls[0][1]).toEqual({ connection_id: "selected-account", repository_url: "https://github.com/owner/private", kind, number: 7, labels: [], state: kind === "pr" ? "all" : "open" });
  expect(api.post).not.toHaveBeenCalled();
  expect(screen.getByTestId(`${kind}-open-browser`)).toHaveAttribute("href", `https://github.com/owner/private/${path}/7`);
});

test.each(cases)("$kind access invalidation cancels and withholds a late private response", async ({ kind, Viewer, field, path, label }) => {
  let resolve: (value: unknown) => void = () => {};
  read.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  render(<Viewer template={template(field)} open setOpen={() => {}} />);
  await waitFor(() => expect(read).toHaveBeenCalledTimes(1));
  act(() => mockInvalidate());
  expect(read.mock.calls[0][2].aborted).toBe(true);
  await act(async () => resolve({ [kind]: resource(path), fetched_at: "now" }));
  expect(screen.queryByTestId(`${kind}-viewer-content`)).toBeNull();
  expect(screen.queryByText("Private content")).toBeNull();
  expect(read).toHaveBeenCalledTimes(1);
  read.mockResolvedValue({ [kind]: resource(path), fetched_at: "now" });
  fireEvent.click(screen.getByRole("button", { name: `Refresh ${label}` }));
  await screen.findByTestId(`${kind}-viewer-content`);
  expect(read).toHaveBeenCalledTimes(2);
});

test.each(cases)("$kind private read failure never falls back to the host service", async ({ Viewer, field }) => {
  read.mockRejectedValue(Error("private-provider-details"));
  render(<Viewer template={template(field)} open setOpen={() => {}} />);
  expect(await screen.findByRole("alert")).not.toHaveTextContent("private-provider-details");
  expect(api.post).not.toHaveBeenCalled();
});

test.each(cases)("$kind explicit host selection uses only the host viewer", async ({ kind, Viewer, field, path }) => {
  (api.post as jest.Mock).mockResolvedValue({ data: { schema_version: `laomedo.${kind === "pr" ? "pr" : "issue"}-inspection.v1`, [kind]: resource(path), fetched_at: "now" } });
  const selected = { ...template(field), github_connection: { value: "host" } };
  render(<Viewer template={selected} open setOpen={() => {}} />);
  await screen.findByTestId(`${kind}-viewer-content`);
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(read).not.toHaveBeenCalled();
});
