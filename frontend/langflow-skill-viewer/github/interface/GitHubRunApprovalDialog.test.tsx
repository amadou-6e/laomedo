import { act, fireEvent, render, screen } from "@testing-library/react";
import GitHubRunApprovalDialog, { showGitHubRunApproval } from "./GitHubRunApprovalDialog";
import type { GitHubRunPlan } from "../models";

jest.mock("@/modals/baseModal", () => {
  const Modal = ({ open, children }: any) => open ? <div role="dialog">{children}</div> : null;
  Modal.Header = ({ children, description }: any) => <header>{children}<p>{description}</p></header>;
  Modal.Content = ({ children }: any) => <main>{children}</main>;
  Modal.Footer = ({ children }: any) => <footer>{children}</footer>;
  return { __esModule: true, default: Modal };
});
const plan: GitHubRunPlan = { reference: "p".repeat(43), nodes: [
  { principal: { id: 1, login: "owner" }, generation: 1, selection: { vertex_id: "pr", connection_id: "account", kind: "pr", repository: { id: 2, full_name: "owner/private", private: true }, number: 12, operations: ["modify", "close"] } },
  { principal: { id: 3, login: "other" }, generation: 2, selection: { vertex_id: "issue", connection_id: "other-account", kind: "issue", repository: { id: 4, full_name: "other/repo", private: true }, number: 8, operations: ["modify"] } },
] };

test("one dialog lists both accounts, exact targets and permitted operations without displaying its reference", () => {
  const decide = jest.fn();
  render(<GitHubRunApprovalDialog plan={plan} decide={decide} />);
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  expect(screen.getByText("PR #12")).toBeInTheDocument();
  expect(screen.getByText("Issue #8")).toBeInTheDocument();
  expect(screen.getByText("@owner · owner/private")).toBeInTheDocument();
  expect(screen.getByText("@other · other/repo")).toBeInTheDocument();
  expect(screen.getByText("Modify title, body, labels; Close")).toBeInTheDocument();
  expect(document.body.textContent).not.toContain(plan.reference);
  fireEvent.click(screen.getByRole("button", { name: "Allow and run" }));
  expect(decide).toHaveBeenCalledWith(true);
});

test("abort dismisses an outstanding decision and cannot approve", async () => {
  const controller = new AbortController();
  let result: Promise<boolean>;
  act(() => { result = showGitHubRunApproval(plan, controller.signal); });
  expect(await screen.findByRole("dialog")).toBeInTheDocument();
  act(() => controller.abort());
  await expect(result!).resolves.toBe(false);
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("a newer plan closes the older decision without approving either", async () => {
  let first: Promise<boolean>; let second: Promise<boolean>;
  act(() => { first = showGitHubRunApproval(plan, new AbortController().signal); });
  await screen.findByRole("dialog");
  act(() => { second = showGitHubRunApproval(plan, new AbortController().signal); });
  await expect(first!).resolves.toBe(false);
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  act(() => fireEvent.click(screen.getByRole("button", { name: "Cancel" })));
  await expect(second!).resolves.toBe(false);
});
