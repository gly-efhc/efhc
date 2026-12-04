import { apiRequest } from "../lib/api";
import {
  HUB_SHOP_TRUTH_PATH,
  type HubShopTruthResponse,
} from "../lib/api/generated/economicUserSeams";
import { parseHubShopTruthResponse } from "../lib/api/generated/economicUserSeamValidators";

export { createBrowserShopAccessKey as createShopLauncherAccess } from "./browserShop.service";

export async function getShopLauncherTruth(): Promise<
  HubShopTruthResponse
> {
  const raw = await apiRequest<unknown>(HUB_SHOP_TRUTH_PATH, "GET");
  return parseHubShopTruthResponse(raw);
}
