/** The host sentinel selects the existing host service, never a saved account. */
export function savedGitHubAccount(value: unknown): string {
  return typeof value === "string" && value !== "host" ? value : "";
}
