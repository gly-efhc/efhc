export function isAdminVisualProofMode(): boolean {
  // The live Genesis TEST backend must supply real events, never visual fixtures.
  return process.env.NEXT_PUBLIC_EFHC_ADMIN_VISUAL_PROOF === "1" &&
    process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE !== "demo_backend";
}
