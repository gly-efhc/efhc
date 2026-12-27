/** The ranking API supplies the EFHC profile name, not a Telegram handle. */
export function rankProfileName(username: string | null | undefined, hiddenLabel: string): string {
  return username || hiddenLabel;
}
